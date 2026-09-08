const vscode = require('vscode')

function getWebviewContent(meowReply) {
    return `<!DOCTYPE html>
    <html>
    <body>
        <h1>🐱 Meow</h1>
        <pre id="response">${meowReply}</pre>
        <button onclick="applyFix()">Apply Fix</button>
        <script>
            const vscode = acquireVsCodeApi();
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

async function handleCommand(skill){
    const editor=vscode.window.activeTextEditor
    if(!editor) return
    const selection=editor.selection
    const selectedCode=editor.document.getText(selection)
    const language=editor.document.languageId

    console.log(selectedCode)
    console.log(language)

    const panel=vscode.window.createWebviewPanel(
        'meow',
        '🐱 Meow',
        vscode.ViewColumn.Beside,
        {enableScripts:true}
    )
    
    panel.webview.html = `<html><body><h1>🐱 Meow</h1><p>Thinking...</p></body></html>`

    panel.webview.onDidReceiveMessage(async message => {
        console.log('Message received:', message)
        if (message.command === 'applyFix') {
            const doc = await vscode.workspace.openTextDocument(editor.document.uri)
            const activeEditor = await vscode.window.showTextDocument(doc, vscode.ViewColumn.One)
            activeEditor.edit(edit => {
                edit.replace(selection, message.code)
            })
        }
    })
    const prompt=`${skill} this ${language} code: ${selectedCode}`
    const response=await fetch('http://localhost:8000/api/chat',{
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({
            message:prompt,
            history:[]
        })
    })

    const data=await response.json()
    const meowReply=data.response

    panel.webview.html=getWebviewContent(meowReply)
}

function activate(context) {
    vscode.window.showInformationMessage('Meow activated!')  // add here
    
    console.log('Meow is alive!')
    const explain=vscode.commands.registerCommand('meow.explain',()=>handleCommand('explain'))
    const debug=vscode.commands.registerCommand('meow.debug',()=>handleCommand('debug'))
    const review=vscode.commands.registerCommand('meow.review',()=>handleCommand('review'))
    context.subscriptions.push(explain)
    context.subscriptions.push(debug)
    context.subscriptions.push(review)    
    const provider=vscode.languages.registerInlineCompletionItemProvider(
        {pattern:'**'},
        {
            provideInlineCompletions:async(document,position)=>{
                const startLine=Math.max(0,position.line-3)
                const endLine=Math.min(document.lineCount-1,position.line+3)
                const prefix = document.getText(
                    new vscode.Range(new vscode.Position(startLine,0), position)
                )
                const suffix = document.getText(
                    new vscode.Range(position, new vscode.Position(endLine, 0))
                )
                console.log(prefix)
                console.log(suffix)

                const response = await fetch('http://localhost:8000/api/complete', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        prefix: prefix,
                        suffix: suffix,
                        language: document.languageId
                    })
                })

                const data = await response.json()
                const completion = data.completion

                return {
                    items: [
                        new vscode.InlineCompletionItem(completion)
                    ]
                }
            }
        }
    )
    context.subscriptions.push(provider)
    const complete=vscode.commands.registerCommand('meow.complete',async()=>{
        const editor = vscode.window.activeTextEditor
        if (!editor) return
        const position = editor.selection.active
        const document = editor.document
        const startLine=Math.max(0,position.line-3)
        const endLine=Math.min(document.lineCount-1,position.line+3)
        const prefix = document.getText(
            new vscode.Range(new vscode.Position(startLine,0), position)
        )
        const suffix = document.getText(
            new vscode.Range(position, new vscode.Position(endLine, 0))
        )
        console.log(prefix)
        console.log(suffix)

        const response = await fetch('http://localhost:8000/api/complete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                prefix: prefix,
                suffix: suffix,
                language: document.languageId
            })
        })

        const data = await response.json()
        const completion = data.completion

        editor.edit(edit => {
            edit.insert(position, completion)
        })
    })
    context.subscriptions.push(complete)
}

function deactivate() {}

module.exports = { activate, deactivate }