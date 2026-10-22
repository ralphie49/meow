const vscode = require('vscode')
const path = require('path')
const crypto = require('crypto')

const INLINE_COMPLETION_ENABLED = false

function serverUrl() {
    const url = vscode.workspace.getConfiguration('meow').get('serverUrl', 'http://127.0.0.1:8000')
    return String(url).replace(/\/+$/, '')
}

async function streamNdjson(response, onEvent) {
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    const flushLines = async () => {
        let idx
        while ((idx = buffer.indexOf('\n')) >= 0) {
            const line = buffer.slice(0, idx).trim()
            buffer = buffer.slice(idx + 1)
            if (!line) continue
            try {
                await onEvent(JSON.parse(line))
            } catch (e) {
                console.error('Bad stream line:', line, e)
            }
        }
    }

    while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        await flushLines()
    }
    buffer += decoder.decode()
    if (buffer.trim()) buffer += '\n'
    await flushLines()
}

function isSensitiveFile(document) {
    const name = path.basename(document.fileName).toLowerCase()
    return document.languageId === 'dotenv'
        || name.startsWith('.env')
        || /\.(pem|key|p12|pfx|crt)$/.test(name)
        || /secret|credential|id_rsa|password/.test(name)
}

function getCompletionContext(document, position) {
    const startLine = Math.max(0, position.line - 3)
    const endLine = Math.min(document.lineCount - 1, position.line + 3)
    const prefix = document.getText(
        new vscode.Range(new vscode.Position(startLine, 0), position)
    )
    const suffix = document.getText(
        new vscode.Range(position, new vscode.Position(endLine, document.lineAt(endLine).text.length))
    )
    return { prefix, suffix }
}

class MeowViewProvider {
    constructor(context) {
        this._context = context
    }

    // Returns false when the request failed (nothing from it should be saved to the chat history)
    async _consume(webviewView, response) {
        const post = msg => webviewView.webview.postMessage(msg)

        if (!response.ok) {
            let detail = ''
            try { detail = (await response.json()).detail } catch {}
            post({ token: `Server error (${response.status}) ${typeof detail === 'string' ? detail : JSON.stringify(detail)}` })
            post({ streamDone: true })
            return false
        }

        let awaiting = false
        await streamNdjson(response, event => {
            if (event.type === 'token') {
                post({ token: event.text })
            } else if (event.type === 'confirmation') {
                awaiting = true
                post({ awaitingConfirmation: event })
            } else if (event.type === 'error') {
                post({ token: `\n[Error: ${event.message}]` })
            }
        })

        if (!awaiting) post({ streamDone: true })
        return true
    }

    resolveWebviewView(webviewView) {
        const extensionUri = this._context.extensionUri
        let history = this._context.workspaceState.get('meow_history', [])
        let turnFailed = false   // the current request failed: its text is an error message, not an answer

        webviewView.webview.options = {
            enableScripts: true,
            localResourceRoots: [vscode.Uri.joinPath(extensionUri, 'media')]
        }

        webviewView.webview.onDidReceiveMessage(async message => {

            if (message.command === 'ready') {
                const ui = this._context.workspaceState.get('meow_ui', [])
                webviewView.webview.postMessage({ restore: { ui, legacy: history } })
                return
            }
            if (message.command === 'saveUi') {
                if (Array.isArray(message.log)) {
                    this._context.workspaceState.update('meow_ui', message.log.slice(-200))
                }
                return
            }
            if (message.command === 'streamDone') {
                const failed = turnFailed
                turnFailed = false
                if (message.fullText && !failed) {
                    history.push({ role: 'assistant', content: message.fullText })
                    this._context.workspaceState.update('meow_history', history)
                }
                return
            }

            let rollback = null
            try {
                if (message.command === 'confirmationResponse') {
                    const response = await fetch(`${serverUrl()}/api/approve`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            confirmation_id: message.data.confirmation_id,
                            approved: message.approved
                        })
                    })
                    if (!(await this._consume(webviewView, response))) turnFailed = true
                    return
                }

                if (message.command !== 'chat') return

                const workspace = await getWorkspacePath(this._context)
                if (!workspace) {
                    webviewView.webview.postMessage({ token: 'No workspace folder is open.' })
                    webviewView.webview.postMessage({ streamDone: true })
                    return
                }

                const historyForRequest = [...history]
                const userEntry = { role: 'user', content: message.message }
                history.push(userEntry)
                await this._context.workspaceState.update('meow_history', history)
                // if the request fails, take the question back out so history never has two user turns in a row
                rollback = async () => {
                    const at = history.lastIndexOf(userEntry)
                    if (at >= 0) history.splice(at, 1)
                    await this._context.workspaceState.update('meow_history', history)
                }

                const response = await fetch(`${serverUrl()}/api/agent`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        task: message.message,
                        workspace: workspace,
                        history: historyForRequest
                    })
                })
                if (!(await this._consume(webviewView, response))) {
                    turnFailed = true
                    await rollback()
                }
            } catch (e) {
                turnFailed = true
                if (rollback) await rollback()
                webviewView.webview.postMessage({ token: `Could not reach the Meow server: ${e.message}` })
                webviewView.webview.postMessage({ streamDone: true })
            }
        })

        webviewView.webview.html = getChatHTML(webviewView.webview, extensionUri)
    }
}

function escapeHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;')
}

function getWebviewContent(meowReply) {
    return `<!DOCTYPE html>
    <html>
    <body>
        <h1>🐱 meow</h1>
        <pre id="response">${escapeHtml(meowReply)}</pre>
        <button onclick="applyFix()">Apply Fix</button>
        <script>
            const vscode = acquireVsCodeApi();
            vscode.postMessage({ command: 'ready' })
            function applyFix() {
                const fullText = document.getElementById('response').innerText;
                const match = fullText.match(/\x60\x60\x60[\\w]*\\n([\\s\\S]*?)\x60\x60\x60/);
                const code = match ? match[1] : fullText;
                vscode.postMessage({ command: 'applyFix', code: code });
            }
        <\/script>
    </body>
    </html>`
}

async function getWorkspacePath(context) {
    const activeEditor = vscode.window.activeTextEditor
    if (activeEditor) {
        const folder = vscode.workspace.getWorkspaceFolder(activeEditor.document.uri)
        if (folder) return folder.uri.fsPath
    }

    const folders = vscode.workspace.workspaceFolders || []
    if (folders.length === 1) return folders[0].uri.fsPath

    if (folders.length > 1) {
        const remembered = context.workspaceState.get('meow_folder')
        if (remembered && folders.some(f => f.uri.fsPath === remembered)) return remembered
        const pick = await vscode.window.showWorkspaceFolderPick({
            placeHolder: 'Which folder should Meow work in?'
        })
        if (pick) {
            await context.workspaceState.update('meow_folder', pick.uri.fsPath)
            return pick.uri.fsPath
        }
        return null
    }

    const picked = await vscode.window.showOpenDialog({
        canSelectFolders: true,
        canSelectFiles: false,
        openLabel: 'Select workspace for Meow'
    })
    return picked?.[0]?.fsPath || null
}

async function handleCommand(skill) {
    const editor = vscode.window.activeTextEditor
    if (!editor) return
    const selection = editor.selection
    const selectedCode = editor.document.getText(selection)
    const language = editor.document.languageId

    if (isSensitiveFile(editor.document)) {
        vscode.window.showWarningMessage('Meow will not send this file to the server.')
        return
    }

    const panel = vscode.window.createWebviewPanel(
        'meow',
        '🐱 meow',
        vscode.ViewColumn.Beside,
        { enableScripts: true }
    )

    panel.webview.html = `<html><body><h1>🐱 meow</h1><p>Thinking...</p></body></html>`

    panel.webview.onDidReceiveMessage(async message => {
        if (message.command === 'applyFix') {
            const doc = await vscode.workspace.openTextDocument(editor.document.uri)
            const activeEditor = await vscode.window.showTextDocument(doc, vscode.ViewColumn.One)
            activeEditor.edit(edit => {
                edit.replace(selection, message.code)
            })
        }
    })

    try {
        const prompt = `${skill} this ${language} code: ${selectedCode}`
        const response = await fetch(`${serverUrl()}/api/chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message: prompt,
                history: []
            })
        })
        if (!response.ok) {
            panel.webview.html = getWebviewContent(`Server error (${response.status})`)
            return
        }
        const data = await response.json()
        panel.webview.html = getWebviewContent(data.response ?? '')
    } catch (e) {
        panel.webview.html = getWebviewContent(`Could not reach the Meow server: ${e.message}`)
    }
}

function getChatHTML(webview, extensionUri) {
    const nonce = crypto.randomBytes(16).toString('hex')
    const css = webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'chat.css'))
    const js = webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'chat.js'))
    return `<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta http-equiv="Content-Security-Policy"
          content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}';">
    <link href="${css}" rel="stylesheet">
</head>
<body>
    <div id="header">🐱 meow</div>
    <div id="messages"></div>
    <div id="input-area">
        <textarea id="input" rows="1" placeholder="Ask Meow..."></textarea>
        <button id="send" title="Send">↑</button>
    </div>
    <script nonce="${nonce}" src="${js}"></script>
</body>
</html>`
}

function activate(context) {
    vscode.window.registerWebviewViewProvider(
        'meow.chatView',
        new MeowViewProvider(context),
        { webviewOptions: { retainContextWhenHidden: true } }
    )

    const explain = vscode.commands.registerCommand('meow.explain', () => handleCommand('explain'))
    const debug = vscode.commands.registerCommand('meow.debug', () => handleCommand('debug'))
    const review = vscode.commands.registerCommand('meow.review', () => handleCommand('review'))
    context.subscriptions.push(explain, debug, review)

    if (INLINE_COMPLETION_ENABLED) {
        const provider = vscode.languages.registerInlineCompletionItemProvider(
            { pattern: '**' },
            {
                provideInlineCompletions: async (document, position, ctx, token) => {
                    if (isSensitiveFile(document)) return

                    await new Promise(resolve => setTimeout(resolve, 400))
                    if (token.isCancellationRequested) return

                    const { prefix, suffix } = getCompletionContext(document, position)
                    const controller = new AbortController()
                    token.onCancellationRequested(() => controller.abort())

                    try {
                        const response = await fetch(`${serverUrl()}/api/complete`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ prefix, suffix, language: document.languageId }),
                            signal: controller.signal
                        })
                        if (!response.ok) return
                        const data = await response.json()
                        if (!data.completion || token.isCancellationRequested) return
                        return {
                            items: [new vscode.InlineCompletionItem(
                                data.completion, new vscode.Range(position, position))]
                        }
                    } catch {
                        return
                    }
                }
            }
        )
        context.subscriptions.push(provider)
    }

    const complete = vscode.commands.registerCommand('meow.complete', async () => {
        const editor = vscode.window.activeTextEditor
        if (!editor) return
        const document = editor.document
        if (isSensitiveFile(document)) return

        const position = editor.selection.active
        const { prefix, suffix } = getCompletionContext(document, position)

        try {
            const response = await fetch(`${serverUrl()}/api/complete`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ prefix, suffix, language: document.languageId })
            })
            if (!response.ok) {
                vscode.window.showErrorMessage(`Meow: server error (${response.status})`)
                return
            }
            const data = await response.json()
            if (!data.completion) return
            editor.edit(edit => {
                edit.insert(position, data.completion)
            })
        } catch (e) {
            vscode.window.showErrorMessage(`Meow: could not reach the server (${e.message})`)
        }
    })
    context.subscriptions.push(complete)

    const clearHistory = vscode.commands.registerCommand('meow.clearHistory', async () => {
        await context.workspaceState.update('meow_history', [])
        await context.workspaceState.update('meow_ui', [])
        vscode.window.showInformationMessage('Meow history cleared. Reload the window.')
    })
    context.subscriptions.push(clearHistory)
}

function deactivate() {}

module.exports = { activate, deactivate }