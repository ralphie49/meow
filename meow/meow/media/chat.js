(function () {
    const vscode = acquireVsCodeApi()
    const messagesEl = document.getElementById('messages')
    const input = document.getElementById('input')
    const sendBtn = document.getElementById('send')
    const attachFileBtn = document.getElementById('attach-file')
    const attachFolderBtn = document.getElementById('attach-folder')
    const attachmentList = document.getElementById('attachment-list')

    let busy = false
    let current = null      // element of the assistant segment being streamed
    let segmentText = ''    // raw text of that segment
    let fullResponse = ''   // everything the assistant said this turn (saved to model history)
    let drawQueued = false
    let attachments = []

    // What the panel shows (messages AND approval cards). Saved by the extension so it
    // survives a reload. This is separate from the model history, which only holds
    // user text and final answers.
    let uiLog = []
    const MAX_UI = 200

    function saveUi() {
        if (uiLog.length > MAX_UI) uiLog = uiLog.slice(-MAX_UI)
        vscode.postMessage({ command: 'saveUi', log: uiLog })
    }

    // ---------- markdown (escape first, then add our own tags: safe against HTML injection) ----------

    function escapeHtml(s) {
        return String(s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;')
    }

    function inline(s) {
        return s
            .replace(/`([^`\n]+)`/g, '<code>$1</code>')
            .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
    }

    function renderText(text) {
        let html = ''
        let para = []
        let list = null
        const flushPara = () => {
            if (para.length) { html += '<p>' + para.join('<br>') + '</p>'; para = [] }
        }
        const closeList = () => {
            if (list) { html += '</' + list + '>'; list = null }
        }
        for (const line of text.split('\n')) {
            let m
            if (!line.trim()) { flushPara(); closeList(); continue }
            if ((m = line.match(/^#{1,6}\s+(.*)$/))) {
                flushPara(); closeList()
                html += '<h4>' + inline(m[1]) + '</h4>'
                continue
            }
            if ((m = line.match(/^\s*[-*]\s+(.*)$/))) {
                flushPara()
                if (list !== 'ul') { closeList(); html += '<ul>'; list = 'ul' }
                html += '<li>' + inline(m[1]) + '</li>'
                continue
            }
            if ((m = line.match(/^\s*\d+\.\s+(.*)$/))) {
                flushPara()
                if (list !== 'ol') { closeList(); html += '<ol>'; list = 'ol' }
                html += '<li>' + inline(m[1]) + '</li>'
                continue
            }
            closeList()
            para.push(inline(line))
        }
        flushPara(); closeList()
        return html
    }

    function renderMarkdown(src) {
        const escaped = escapeHtml(src)
        // an unclosed fence (still streaming) runs to the end of the text
        const fence = /```([\w+-]*)\n([\s\S]*?)(?:```|$)/g
        let html = ''
        let last = 0
        let m
        while ((m = fence.exec(escaped)) !== null) {
            html += renderText(escaped.slice(last, m.index))
            html += '<pre><code>' + m[2].replace(/\n$/, '') + '</code></pre>'
            last = fence.lastIndex
        }
        html += renderText(escaped.slice(last))
        return html
    }

    // ---------- messages ----------

    function nearBottom() {
        return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 80
    }

    function scrollDown() {
        messagesEl.scrollTop = messagesEl.scrollHeight
    }

    // draws a message; does NOT record it (callers record what should be saved)
    function addMessage(sender, text) {
        const stick = nearBottom()
        const div = document.createElement('div')
        div.className = 'message ' + sender
        if (sender === 'user') div.textContent = text
        else div.innerHTML = renderMarkdown(text)
        messagesEl.appendChild(div)
        if (stick || sender === 'user') scrollDown()
    }

    function addUserTurn(text, names = []) {
        const display = names.length ? `${text}\n\n📎 ${names.join(', ')}` : text
        addMessage('user', display)
    }

    function renderAttachments() {
        attachmentList.replaceChildren()
        attachments.forEach(item => {
            const chip = document.createElement('span')
            chip.className = 'attachment-chip'
            const name = document.createElement('span')
            name.className = 'attachment-name'
            name.textContent = item.name
            const remove = document.createElement('button')
            remove.className = 'attachment-remove'
            remove.type = 'button'
            remove.textContent = '×'
            remove.title = `Remove ${item.name}`
            remove.setAttribute('aria-label', `Remove ${item.name}`)
            remove.disabled = busy
            remove.addEventListener('click', () => {
                vscode.postMessage({ command: 'removeAttachment', id: item.id })
                attachments = attachments.filter(attachment => attachment.id !== item.id)
                renderAttachments()
            })
            chip.append(name, remove)
            attachmentList.appendChild(chip)
        })
        attachmentList.hidden = attachments.length === 0
    }

    function draw() {
        drawQueued = false
        if (!current) return
        const stick = nearBottom()
        current.innerHTML = renderMarkdown(segmentText)
        if (stick) scrollDown()
    }

    function appendToken(token) {
        if (!current) {
            // never start a bubble with whitespace: this is what caused the blank gaps
            token = token.replace(/^\s+/, '')
            if (!token) return
            current = document.createElement('div')
            current.className = 'message meow'
            messagesEl.appendChild(current)
            segmentText = ''
        }
        segmentText += token
        fullResponse += token
        if (!drawQueued) {
            drawQueued = true
            requestAnimationFrame(draw)
        }
    }

    function endSegment() {
        if (current) {
            draw()
            if (segmentText) {
                uiLog.push({ t: 'meow', text: segmentText })
                saveUi()
            }
        }
        current = null
        segmentText = ''
    }

    // ---------- confirmation card ----------

    // edits and overwrites show a diff and use Accept / Reject; commands and deletes keep Allow / Deny
    const EDIT_KINDS = ['edit_file', 'write_file']

    const TITLES = {
        run_command: 'Meow wants to run a command',
        delete_file: 'Meow wants to delete a file',
        edit_file: 'Meow wants to edit a file',
        write_file: 'Meow wants to overwrite a file',
        mcp_call: 'Meow wants to use an external tool'
    }

    // The diff is built with textContent only, so file contents can never inject HTML.
    // The first two lines of a unified diff are the ---/+++ file headers; after that a line
    // starting with - or + is a removed or added line, even if it looks like a header.
    function diffClass(line, index) {
        if (index < 2 && (line.startsWith('---') || line.startsWith('+++'))) return ' diff-meta'
        if (line.startsWith('@@')) return ' diff-hunk'
        if (line.startsWith('+')) return ' diff-add'
        if (line.startsWith('-')) return ' diff-del'
        return ''
    }

    function buildDiff(diff) {
        const box = document.createElement('div')
        box.className = 'card-diff'
        const inner = document.createElement('div')
        inner.className = 'diff-inner'
        String(diff).split('\n').forEach((line, index) => {
            const row = document.createElement('div')
            row.className = 'diff-line' + diffClass(line, index)
            row.textContent = line === '' ? ' ' : line
            inner.appendChild(row)
        })
        box.appendChild(inner)
        return box
    }

    function buildCard(entry) {
        const isEdit = EDIT_KINDS.includes(entry.kind)
        const card = document.createElement('div')
        card.className = 'card'

        const title = document.createElement('div')
        title.className = 'card-title'
        // a brand-new file arrives as write_file too; only the diff text tells it apart from an overwrite
        const isNewFile = entry.kind === 'write_file' && String(entry.diff || '').startsWith('(new file)')
        title.textContent = isNewFile ? 'Meow wants to create a file' : (TITLES[entry.kind] || TITLES.run_command)

        const cmd = document.createElement('pre')
        cmd.className = 'card-command'
        cmd.textContent = entry.command

        card.append(title)
        // Meow's own warning (text only): the proposal came after external tool output, or looks risky.
        // It sits above the command so it is read before the buttons are reached.
        if (entry.warning) {
            card.classList.add('warned')
            const warning = document.createElement('div')
            warning.className = 'card-warning'
            warning.setAttribute('role', 'alert')
            const label = document.createElement('strong')
            label.textContent = 'Check this carefully. '
            const reason = document.createElement('span')
            reason.textContent = entry.warning
            warning.append(label, reason)
            card.append(warning)
        }
        card.append(cmd)
        if (isEdit && entry.diff) card.append(buildDiff(entry.diff))

        const yes = isEdit ? 'Accept' : 'Allow'
        const no = isEdit ? 'Reject' : 'Deny'

        const statusEl = allowed => {
            const status = document.createElement('div')
            status.className = 'card-row card-status'
            status.textContent = allowed
                ? (isEdit ? '✓ Accepted' : '✓ Allowed')
                : (isEdit ? '✗ Rejected' : '✗ Denied')
            card.classList.add(allowed ? 'allowed' : 'denied')
            return status
        }

        if (entry.status !== 'pending') {
            card.append(statusEl(entry.status === 'allowed'))
            return card
        }

        const actions = document.createElement('div')
        actions.className = 'card-row'
        const allow = document.createElement('button')
        allow.className = 'btn primary'
        allow.textContent = yes
        const deny = document.createElement('button')
        deny.className = 'btn secondary'
        deny.textContent = no
        actions.append(allow, deny)

        const decide = approved => {
            entry.status = approved ? 'allowed' : 'denied'
            saveUi()
            vscode.postMessage({ command: 'confirmationResponse', approved, data: entry.data })
            actions.replaceWith(statusEl(approved))
        }
        allow.addEventListener('click', () => decide(true))
        deny.addEventListener('click', () => decide(false))

        card.append(actions)
        return card
    }

    function addConfirmation(data) {
        endSegment()
        const entry = {
            t: 'card',
            kind: data.kind,
            command: data.command,
            diff: data.diff,
            warning: data.warning,
            data: { confirmation_id: data.confirmation_id },   // all the server needs back; the diff is kept once, above
            status: 'pending'
        }
        uiLog.push(entry)
        saveUi()
        messagesEl.appendChild(buildCard(entry))
        scrollDown()
    }

    // ---------- restore after a reload ----------

    function restore(ui, legacy) {
        messagesEl.replaceChildren()
        if (ui.length) {
            uiLog = ui
            ui.forEach(entry => {
                if (entry.t === 'user') addUserTurn(entry.text, entry.attachments || [])
                else if (entry.t === 'meow') addMessage('meow', entry.text)
                else if (entry.t === 'card') messagesEl.appendChild(buildCard(entry))
            })
            const last = ui[ui.length - 1]
            if (last.t === 'card' && last.status === 'pending') setBusy(true)
        } else {
            // chats saved before cards were recorded
            legacy.forEach(msg => addMessage(msg.role === 'user' ? 'user' : 'meow', msg.content))
            if (!legacy.length) addMessage('meow', "Hi, I'm meow. Ask me anything about your code.")
        }
        scrollDown()
    }

    // ---------- input ----------

    function setBusy(value) {
        busy = value
        sendBtn.disabled = false
        sendBtn.textContent = value ? '■' : '↑'
        sendBtn.title = value ? 'Stop' : 'Send'
        attachFileBtn.disabled = value
        attachFolderBtn.disabled = value
        renderAttachments()
    }

    function autosize() {
        input.style.height = 'auto'
        input.style.height = Math.min(input.scrollHeight, 160) + 'px'
    }

    function send() {
        if (busy) {
            vscode.postMessage({ command: 'cancel' })
            return
        }
        const text = input.value.trim() || (attachments.length ? 'Please inspect the attached files.' : '')
        if (!text) return
        const sentAttachments = attachments.map(item => ({ id: item.id, name: item.name }))
        setBusy(true)
        addUserTurn(text, sentAttachments.map(item => item.name))
        uiLog.push({ t: 'user', text, attachments: sentAttachments.map(item => item.name) })
        saveUi()
        input.value = ''
        autosize()
        attachments = []
        renderAttachments()
        current = null
        segmentText = ''
        fullResponse = ''
        vscode.postMessage({
            command: 'chat',
            message: text,
            attachmentIds: sentAttachments.map(item => item.id)
        })
    }

    sendBtn.addEventListener('click', send)
    attachFileBtn.addEventListener('click', () => vscode.postMessage({ command: 'attachFiles' }))
    attachFolderBtn.addEventListener('click', () => vscode.postMessage({ command: 'attachFolder' }))
    input.addEventListener('input', autosize)
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
            e.preventDefault()
            send()
        }
    })

    // ---------- messages from the extension ----------

    window.addEventListener('message', event => {
        const data = event.data
        if (data.restore) {
            restore(data.restore.ui || [], data.restore.legacy || [])
        }
        if (data.attachmentsChanged) {
            attachments = data.attachmentsChanged
            renderAttachments()
        }
        if (data.awaitingConfirmation) {
            addConfirmation(data.awaitingConfirmation)
        }
        if (data.token) {
            appendToken(data.token)
        }
        if (data.streamDone) {
            endSegment()
            setBusy(false)
            // notices from the server ([LLM error: ...], [Max iterations ...]) are not something the assistant said
            const text = fullResponse.replace(/\n?\[(?:LLM error:|Max iterations reached|Error:)[^\n]*/g, '').trim()
            fullResponse = ''
            vscode.postMessage({ command: 'streamDone', fullText: text })
        }
    })

    addMessage('meow', "Hi, I'm meow. Ask me anything about your code.")
    vscode.postMessage({ command: 'ready' })
})()