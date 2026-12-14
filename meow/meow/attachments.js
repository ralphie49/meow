const fs = require('fs/promises')
const path = require('path')

const MAX_FILE_BYTES = 200_000
const MAX_ATTACHMENTS = 20
const MAX_TOTAL_BYTES = 512_000
const MAX_SCANNED_DIRECTORIES = 1000
const IGNORED_DIRECTORIES = new Set(['.git', 'node_modules', 'venv', '.venv', '__pycache__'])
const SENSITIVE_NAMES = new Set(['.env', '.npmrc', '.pypirc', '.netrc'])
const SAFE_ENV_TEMPLATES = new Set(['.env.example', '.env.sample', '.env.template'])
const SECRET_PATTERNS = [
    /\bAKIA[0-9A-Z]{16}\b/,
    /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/,
    /\b(?:sk|nvapi)-[A-Za-z0-9_-]{20,}\b/,
    /\bgh[pousr]_[A-Za-z0-9]{36,}\b/,
    /\bxox[abprs]-[A-Za-z0-9-]{10,}\b/,
    /\bAIza[0-9A-Za-z_-]{35}\b/,
    /\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}\b/,
    /\bnpm_[A-Za-z0-9]{36}\b/,
    /\bpypi-AgE[A-Za-z0-9_-]{50,}\b/,
    /\bhf_[A-Za-z0-9]{30,}\b/,
    /\bglpat-[A-Za-z0-9_-]{20,}\b/,
    /\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b/,
    /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/,
    /\bAccountKey=[A-Za-z0-9+/]{40,}={0,2}\b/,
    /\b[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)s?[\w.-]*\s*[:=]\s*["']?[^\s"',;&]{8,}/i
]

function attachmentPathProblem(filePath) {
    const parts = filePath.split(/[\\/]/).map(part => part.toLowerCase())
    const name = parts[parts.length - 1]
    if (parts.includes('.git')) return 'files inside .git cannot be attached'
    if (SENSITIVE_NAMES.has(name) || (name.startsWith('.env.') && !SAFE_ENV_TEMPLATES.has(name))) {
        return 'credential files cannot be attached'
    }
    if (/\.(pem|key|p12|pfx|crt)$/.test(name)
        || /^(id_rsa|id_ed25519|id_ecdsa|id_dsa)/.test(name)
        || /secret|credential|password/.test(name)) {
        return 'files that look like credentials or keys cannot be attached'
    }
    return null
}

async function loadAttachment(filePath, name, trustedRoot) {
    const problem = attachmentPathProblem(filePath)
    if (problem) throw new Error(problem)

    const realPath = await fs.realpath(filePath)
    if (trustedRoot) {
        const realRoot = await fs.realpath(trustedRoot)
        const relative = path.relative(realRoot, realPath)
        if (!relative || relative.startsWith(`..${path.sep}`) || relative === '..' || path.isAbsolute(relative)) {
            throw new Error('folder attachments cannot include files outside the selected folder')
        }
    }

    const stat = await fs.stat(realPath)
    if (!stat.isFile()) throw new Error('only regular text files can be attached')
    if (stat.size > MAX_FILE_BYTES) {
        throw new Error(`file exceeds the ${MAX_FILE_BYTES}-byte attachment limit`)
    }

    const buffer = await fs.readFile(realPath)
    if (buffer.length > MAX_FILE_BYTES) {
        throw new Error(`file exceeds the ${MAX_FILE_BYTES}-byte attachment limit`)
    }
    if (buffer.includes(0)) throw new Error('binary files cannot be attached')
    const content = buffer.toString('utf8')
    if (!Buffer.from(content, 'utf8').equals(buffer)) throw new Error('file is not valid UTF-8 text')
    if (SECRET_PATTERNS.some(pattern => pattern.test(content))) {
        throw new Error('file appears to contain a credential or secret')
    }

    return { name, content, size: buffer.length, realPath }
}

async function listFolderFiles(folderPath) {
    const pending = [folderPath]
    const files = []
    let scannedDirectories = 0
    while (pending.length && files.length <= MAX_ATTACHMENTS
        && scannedDirectories < MAX_SCANNED_DIRECTORIES) {
        const directory = pending.shift()
        const entries = await fs.readdir(directory, { withFileTypes: true })
        scannedDirectories++
        entries.sort((left, right) => left.name.localeCompare(right.name))
        for (const entry of entries) {
            if (entry.isDirectory()) {
                if (!IGNORED_DIRECTORIES.has(entry.name.toLowerCase())) {
                    pending.push(path.join(directory, entry.name))
                }
            } else if (entry.isFile()) {
                files.push(path.join(directory, entry.name))
                if (files.length > MAX_ATTACHMENTS) break
            }
        }
    }
    return {
        files: files.slice(0, MAX_ATTACHMENTS),
        truncated: files.length > MAX_ATTACHMENTS || pending.length > 0
    }
}

module.exports = {
    MAX_FILE_BYTES,
    MAX_ATTACHMENTS,
    MAX_TOTAL_BYTES,
    MAX_SCANNED_DIRECTORIES,
    attachmentPathProblem,
    loadAttachment,
    listFolderFiles
}
