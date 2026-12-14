// Runs the real media/chat.js in a simulated webview (jsdom) and checks the approval card.
//   npm install jsdom                                   (one time)
//   node tests/webview_check.js <path to the extension's media\chat.js>
// With no path it looks for ../media/chat.js next to this tests folder.
const fs = require('fs')
const path = require('path')
const { JSDOM } = require('jsdom')

const chatJs = process.argv[2] || path.join(__dirname, '..', 'media', 'chat.js')
if (!fs.existsSync(chatJs)) {
    console.error(`chat.js not found at ${chatJs}\nGive the path of the extension's chat.js: node tests/webview_check.js <path>`)
    process.exit(2)
}
console.log(`checking ${path.resolve(chatJs)}\n`)
const source = fs.readFileSync(chatJs, 'utf8')
let failures = 0
function check(name, ok, detail) {
    console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  -> ' + detail))
    if (!ok) failures++
}

// a section that throws counts as one failure instead of stopping the run
function section(fn) {
    try { fn() } catch (e) { check('section ran without an error', false, e.message) }
}

function webview() {
    const dom = new JSDOM(
        '<div id="messages"></div><div id="attachment-list"></div><textarea id="input"></textarea>' +
        '<button id="attach-file"></button><button id="attach-folder"></button><button id="send"></button>',
        { runScripts: 'outside-only', pretendToBeVisual: true })
    const posted = []
    dom.window.acquireVsCodeApi = () => ({ postMessage: m => posted.push(m) })
    dom.window.eval(source)
    const send = data => dom.window.dispatchEvent(new dom.window.MessageEvent('message', { data }))
    return { dom, doc: dom.window.document, posted, send }
}

const WARNING = 'The model proposed this after reading output from an external tool. Check it.'

// 0. file and folder context can be added, removed, and submitted without exposing file bytes to the webview
section(() => {
    const { doc, posted, send } = webview()
    send({ attachmentsChanged: [{ id: 'a1', name: 'src/app.py' }] })
    check('attachment chip displays the selected path', doc.querySelector('.attachment-name')?.textContent === 'src/app.py')
    doc.querySelector('.attachment-remove').click()
    check('removing a chip requests removal by opaque id',
        posted.some(message => message.command === 'removeAttachment' && message.id === 'a1'))
    send({ attachmentsChanged: [{ id: 'a2', name: 'src/app.py' }] })
    doc.getElementById('input').value = 'Review this'
    doc.getElementById('send').click()
    const request = posted.find(message => message.command === 'chat')
    check('chat sends only attachment ids with the prompt',
        request?.message === 'Review this' && request.attachmentIds?.[0] === 'a2'
            && !Object.hasOwn(request, 'attachmentContents'))
})

section(() => {
    const { doc, posted } = webview()
    doc.getElementById('attach-file').click()
    doc.getElementById('attach-folder').click()
    check('file and folder controls request native pickers',
        posted.some(message => message.command === 'attachFiles')
            && posted.some(message => message.command === 'attachFolder'))
})

// 1. a warning is drawn as text, above the command, and the card is marked
section(() => {
    const { doc, send } = webview()
    send({ awaitingConfirmation: { confirmation_id: 'c1', kind: 'run_command', command: 'pip install evil-package', warning: WARNING } })
    const card = doc.querySelector('.card')
    const kids = [...card.children].map(c => c.className.split(' ')[0])
    check('warning is shown on the card', !!card.querySelector('.card-warning') && card.querySelector('.card-warning').textContent.includes(WARNING))
    check('card is marked as warned', card.classList.contains('warned'))
    check('order: title, warning, command, buttons', kids.join(',') === 'card-title,card-warning,card-command,card-row', kids.join(','))
    check('warning is announced as an alert', (card.querySelector('.card-warning') || { getAttribute: () => null }).getAttribute('role') === 'alert')
})

// 2. no warning, no warning line
section(() => {
    const { doc, send } = webview()
    send({ awaitingConfirmation: { confirmation_id: 'c2', kind: 'run_command', command: 'pytest' } })
    const card = doc.querySelector('.card')
    check('no warning line without a warning', !card.querySelector('.card-warning') && !card.classList.contains('warned'))
})

// 3. HTML in the warning can never become markup
section(() => {
    const { doc, send } = webview()
    send({ awaitingConfirmation: { confirmation_id: 'c3', kind: 'run_command', command: 'pytest',
        warning: '<img src=x onerror="window.pwned=1"><b>bold</b>' } })
    const w = doc.querySelector('.card-warning')
    check('warning text cannot inject HTML', !w.querySelector('img') && !w.querySelector('b') && w.textContent.includes('<img src=x'))
})

// 4. edit card: warning sits between the title and the command, diff and Accept/Reject still there
section(() => {
    const { doc, send } = webview()
    send({ awaitingConfirmation: { confirmation_id: 'c4', kind: 'write_file', command: 'notes.md', diff: '(new file) notes.md\nplanted', warning: WARNING } })
    const card = doc.querySelector('.card')
    const kids = [...card.children].map(c => c.className.split(' ')[0])
    check('edit card order', kids.join(',') === 'card-title,card-warning,card-command,card-diff,card-row', kids.join(','))
    check('edit card keeps Accept / Reject', [...card.querySelectorAll('button')].map(b => b.textContent).join('/') === 'Accept/Reject')
})

// 4b. a new file is not called an overwrite; a real overwrite still is
section(() => {
    const a = webview()
    a.send({ awaitingConfirmation: { confirmation_id: 'n1', kind: 'write_file', command: 'notes.md', diff: '(new file) notes.md\nhello' } })
    check('a new file card says create', a.doc.querySelector('.card-title').textContent === 'Meow wants to create a file', a.doc.querySelector('.card-title').textContent)
    const b = webview()
    b.send({ awaitingConfirmation: { confirmation_id: 'n2', kind: 'write_file', command: 'a.txt', diff: '--- a/a.txt\n+++ b/a.txt\n-x\n+y' } })
    check('an overwrite card still says overwrite', b.doc.querySelector('.card-title').textContent === 'Meow wants to overwrite a file')
})

// 5. deciding keeps the warning, replaces the buttons, and sends only the confirmation id back
section(() => {
    const { doc, posted, send } = webview()
    send({ awaitingConfirmation: { confirmation_id: 'c5', kind: 'delete_file', command: 'app.py', warning: WARNING } })
    doc.querySelector('.btn.primary').click()
    const answer = posted.find(m => m.command === 'confirmationResponse')
    check('Allow sends approved + confirmation id only', answer && answer.approved === true && JSON.stringify(answer.data) === '{"confirmation_id":"c5"}', JSON.stringify(answer))
    const card = doc.querySelector('.card')
    check('after deciding: warning kept, buttons gone', !!card.querySelector('.card-warning') && !card.querySelector('button') && card.classList.contains('allowed'))
})

// 6. the warning is saved with the card and drawn again after a reload
section(() => {
    const first = webview()
    first.send({ awaitingConfirmation: { confirmation_id: 'c6', kind: 'run_command', command: 'pip install x', warning: WARNING } })
    const saved = first.posted.filter(m => m.command === 'saveUi').pop().log
    check('warning is saved in the panel log', saved.some(e => e.t === 'card' && e.warning === WARNING))
    const second = webview()
    second.send({ restore: { ui: JSON.parse(JSON.stringify(saved)), legacy: [] } })
    const w = second.doc.querySelector('.card-warning')
    check('warning is drawn again after a reload', !!w && w.textContent.includes(WARNING))
})

// 7. a card from before this change (no warning field) still draws
section(() => {
    const { doc, send } = webview()
    send({ restore: { ui: [{ t: 'card', kind: 'run_command', command: 'pytest', status: 'allowed', data: { confirmation_id: 'old' } }], legacy: [] } })
    check('an old saved card without a warning still draws', !!doc.querySelector('.card') && !doc.querySelector('.card-warning'))
})

console.log(failures ? `\n${failures} check(s) failed` : '\nall checks passed')
process.exit(failures ? 1 : 0)
