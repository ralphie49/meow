const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

// You can import and use all API from the 'vscode' module
// as well as import your extension to test it
const vscode = require('vscode');
const { MAX_ATTACHMENTS, MAX_FILE_BYTES, listFolderFiles, loadAttachment } = require('../attachments');

suite('Extension Test Suite', () => {
	vscode.window.showInformationMessage('Start all tests.');

	test('loads bounded UTF-8 text files', async () => {
		const root = fs.mkdtempSync(path.join(os.tmpdir(), 'meow-attachment-'));
		try {
			const file = path.join(root, 'sample.py');
			fs.writeFileSync(file, 'print("hello")\n');
			const result = await loadAttachment(file, 'sample.py');
			assert.strictEqual(result.content, 'print("hello")\n');
			assert.strictEqual(result.name, 'sample.py');
		} finally {
			fs.rmSync(root, { recursive: true, force: true });
		}
	});

	test('rejects credentials, binary data, secrets, and oversized files', async () => {
		const root = fs.mkdtempSync(path.join(os.tmpdir(), 'meow-attachment-'));
		try {
			const envFile = path.join(root, '.env');
			const binaryFile = path.join(root, 'image.png');
			const secretFile = path.join(root, 'config.txt');
			const largeFile = path.join(root, 'large.txt');
			fs.writeFileSync(envFile, 'KEY=value');
			fs.writeFileSync(binaryFile, Buffer.from([0, 1, 2]));
			fs.writeFileSync(secretFile, 'api_key=abcdefghijklmno');
			fs.writeFileSync(largeFile, 'x'.repeat(MAX_FILE_BYTES + 1));
			await assert.rejects(loadAttachment(envFile, '.env'), /credential files/);
			await assert.rejects(loadAttachment(binaryFile, 'image.png'), /binary files/);
			await assert.rejects(loadAttachment(secretFile, 'config.txt'), /credential or secret/);
			await assert.rejects(loadAttachment(largeFile, 'large.txt'), /attachment limit/);
		} finally {
			fs.rmSync(root, { recursive: true, force: true });
		}
	});

	test('folder attachments reject files outside the selected folder', async () => {
		const root = fs.mkdtempSync(path.join(os.tmpdir(), 'meow-attachment-'));
		const outside = fs.mkdtempSync(path.join(os.tmpdir(), 'meow-outside-'));
		try {
			const file = path.join(outside, 'outside.txt');
			fs.writeFileSync(file, 'not in the selected folder');
			await assert.rejects(loadAttachment(file, 'outside.txt', root), /outside the selected folder/);
		} finally {
			fs.rmSync(root, { recursive: true, force: true });
			fs.rmSync(outside, { recursive: true, force: true });
		}
	});

	test('folder scan is bounded and skips dependency and VCS directories', async () => {
		const root = fs.mkdtempSync(path.join(os.tmpdir(), 'meow-folder-'));
		try {
			fs.mkdirSync(path.join(root, '.git'));
			fs.mkdirSync(path.join(root, 'node_modules'));
			fs.writeFileSync(path.join(root, '.git', 'hidden.txt'), 'skip');
			fs.writeFileSync(path.join(root, 'node_modules', 'hidden.txt'), 'skip');
			for (let i = 0; i < MAX_ATTACHMENTS + 2; i++) {
				fs.writeFileSync(path.join(root, `file-${i}.txt`), 'text');
			}
			const result = await listFolderFiles(root);
			assert.strictEqual(result.files.length, MAX_ATTACHMENTS);
			assert.strictEqual(result.truncated, true);
			assert(result.files.every(file => !file.includes(`${path.sep}.git${path.sep}`)
				&& !file.includes(`${path.sep}node_modules${path.sep}`)));
		} finally {
			fs.rmSync(root, { recursive: true, force: true });
		}
	});
});
