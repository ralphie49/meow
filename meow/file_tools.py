import difflib
import hashlib
import os
import subprocess
import code_search
import sandbox
from command_tools import command_rejection_reason, split_command
from guardrails import check_path, check_content, check_read_size, truncate_output
from pathlib import Path

MAX_DIFF_CHARS = 8000
MISSING_FILE_DIGEST = "meow:missing"


class FileTools:

    def __init__(self,workspace):
        self.workspace=Path(workspace).resolve()
        self._last_eol = "\n"

    def _resolve_safe(self, filepath):
        """Resolve filepath against the workspace and ensure it can't escape it
        via '..', an absolute path, or a symlink."""
        candidate = (self.workspace / filepath).resolve()
        if candidate != self.workspace and self.workspace not in candidate.parents:
            raise ValueError(f"Path '{filepath}' escapes the workspace")
        return candidate

    def _rel(self, path):
        """Workspace-relative path with forward slashes."""
        return Path(path).relative_to(self.workspace).as_posix()

    @staticmethod
    def _read_keep_eol(full_path):
        """Read a text file without translating line endings.
        Returns (text with '\\n' endings, the file's own ending: '\\r\\n' or '\\n')."""
        with open(full_path, "r", encoding="utf-8", newline="") as f:
            raw = f.read()
        eol = "\r\n" if "\r\n" in raw else "\n"
        return raw.replace("\r\n", "\n"), eol

    @staticmethod
    def _write_with_eol(full_path, text, eol):
        """Write text ('\\n' endings) using the given line ending, without letting Python translate it."""
        if eol != "\n":
            text = text.replace("\n", eol)
        with open(full_path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def digest(self, filepath):
        """sha256 of file bytes, MISSING_FILE_DIGEST, or None if the path cannot be checked.
        Used to detect changes between a diff being shown and being approved."""
        try:
            full_path = self._resolve_safe(filepath)
            if not full_path.exists():
                return MISSING_FILE_DIGEST
            return hashlib.sha256(full_path.read_bytes()).hexdigest()
        except (ValueError, OSError):
            return None

    def _all_files(self, path="."):
        BINARY_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".pyc", ".exe", ".dll", ".so", ".vsix", ".zip")
        target = self._resolve_safe(path)
        files = []
        for root, dirs, filenames in os.walk(target):
            dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", "venv", "__pycache__", ".venv")]
            for f in filenames:
                if f.endswith(BINARY_EXTENSIONS):
                    continue
                rel = self._rel(os.path.join(root, f))
                if check_path(rel):          # .env, keys, .git ... never listed or searched
                    continue
                files.append(rel)
        return files

    def _plan_edit(self, filepath, old_text, new_text):
        """Check an edit without writing it.
        Returns (error, full_path, old_content, new_content). error is the tool reply to give
        when the edit cannot be made, otherwise None."""
        try:
            full_path = self._resolve_safe(filepath)
            problem = check_path(full_path.relative_to(self.workspace))
            if problem:
                return f"Refused to edit {filepath}: {problem}", None, None, None
            problem = check_read_size(full_path.stat().st_size)
            if problem:
                return f"Refused to edit {filepath}: {problem}", None, None, None
            content, eol = self._read_keep_eol(full_path)
        except Exception as e:
            return f"Error reading {filepath}: {e}", None, None, None
        self._last_eol = eol
        old_text = old_text.replace("\r\n", "\n")
        new_text = new_text.replace("\r\n", "\n")

        count = content.count(old_text)
        if count == 0:
            return f"old_text not found in {filepath}. No changes made.", None, None, None
        if count > 1:
            return (f"old_text appears {count} times in {filepath} \u2014 not unique, no changes made. "
                    "Include more surrounding context to make the match unique."), None, None, None
        new_content = content.replace(old_text, new_text, 1)
        problem = check_content(new_content, scan=new_text)
        if problem:
            return f"Refused to edit {filepath}: {problem}", None, None, None
        return None, full_path, content, new_content

    def edit_file(self, filepath, old_text, new_text):
        error, full_path, _, new_content = self._plan_edit(filepath, old_text, new_text)
        if error:
            return error
        try:
            self._write_with_eol(full_path, new_content, self._last_eol)
        except Exception as e:
            return f"Error writing {filepath}: {e}"
        return f"Successfully edited {full_path}"

    def _diff(self, filepath, old, new):
        name = Path(filepath).as_posix()
        lines = difflib.unified_diff(old.splitlines(), new.splitlines(),
                                     fromfile=f"a/{name}", tofile=f"b/{name}", lineterm="")
        return truncate_output("\n".join(lines) or "(no changes)", MAX_DIFF_CHARS)

    def edit_preview(self, filepath, old_text, new_text):
        """Returns (error, diff) for an edit_file call, without writing anything.
        error is the tool reply to give when the edit would be refused."""
        error, _, old, new = self._plan_edit(filepath, old_text, new_text)
        if error:
            return error, None
        return None, self._diff(filepath, old, new)

    def write_preview(self, filepath, content):
        """Returns (error, diff) for a write_file call, without writing anything.
        New files get an additions-only diff just like overwrites."""
        try:
            full_path = self._resolve_safe(filepath)
            problem = check_path(full_path.relative_to(self.workspace)) or check_content(content)
            if problem:
                return f"Refused to write {filepath}: {problem}", None
            if not full_path.is_file():
                return None, self._diff(filepath, "", content.replace("\r\n", "\n"))
            problem = check_read_size(full_path.stat().st_size)
            if problem:
                return None, f"(the existing file is not shown: {problem})"
            try:
                old, _ = self._read_keep_eol(full_path)
            except UnicodeDecodeError:
                return None, "(the existing file is not text, so no diff is shown)"
        except Exception as e:
            return f"Error writing {filepath}: {e}", None
        return None, self._diff(filepath, old, content.replace("\r\n", "\n"))

    def read_file(self,filepath):
        try:
            full_path=self._resolve_safe(filepath)
            problem = (check_path(full_path.relative_to(self.workspace))
                       or check_read_size(full_path.stat().st_size))
            if problem:
                return f"Refused to read {filepath}: {problem}"
            print(f"Reading:{full_path}")
            with open(full_path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception as e:
            return f"Error reading {filepath}: {e}"

    def write_file(self,filepath,content):
        try:
            full_path=self._resolve_safe(filepath)
            problem = check_path(full_path.relative_to(self.workspace)) or check_content(content)
            if problem:
                return f"Refused to write {filepath}: {problem}"
            print(f"Writing:{full_path}")
            full_path.parent.mkdir(parents=True, exist_ok=True)
            eol = "\n"
            if full_path.is_file():
                try:
                    eol = self._read_keep_eol(full_path)[1]
                except (OSError, UnicodeDecodeError):
                    pass
            self._write_with_eol(full_path, content.replace("\r\n", "\n"), eol)
            return f"Successfully wrote {full_path}"
        except Exception as e:
            return f"Error writing {filepath}: {e}"

    def delete_problem(self, filepath):
        """Return why this file may not be deleted, or None if it is fine."""
        try:
            full_path = self._resolve_safe(filepath)
        except ValueError as e:
            return str(e)
        problem = check_path(full_path.relative_to(self.workspace))
        if problem:
            return problem
        if not full_path.is_file():
            return f"'{filepath}' is not a file in the workspace"
        return None

    def delete_file(self, filepath):
        problem = self.delete_problem(filepath)
        if problem:
            return f"Refused to delete {filepath}: {problem}"
        try:
            self._resolve_safe(filepath).unlink()
        except Exception as e:
            return f"Error deleting {filepath}: {e}"
        return f"Deleted {filepath}"

    def list_directory(self,path="."):
        return "\n".join(self._all_files(path))

    def run_command(self, command):
        reason = command_rejection_reason(command)
        if reason:
            return f"Command not allowed: {command}. {reason}"
        parts = split_command(command)
        try:
            result = sandbox.run_in_container(self.workspace, parts)
        except sandbox.SandboxError as e:
            return f"Sandbox error: {e}"
        except subprocess.TimeoutExpired:
            return "Command timed out and was stopped"
        except Exception as e:
            return f"Error running command: {e}"
        output = (f"stdout:\n{truncate_output(result.stdout)}\n"
                  f"stderr:\n{truncate_output(result.stderr)}\n"
                  f"exit code: {result.returncode}")
        if result.returncode == 125:
            output += "\nDocker could not start the container. Make sure Docker Desktop is running."
        return output

    def search_codebase(self, query, path="."):
        documents = []
        for rel in self._all_files(path):
            try:
                full = self._resolve_safe(rel)
                if check_read_size(full.stat().st_size):
                    continue
                documents.append((rel, full.read_text(encoding="utf-8")))
            except (ValueError, OSError, UnicodeDecodeError):
                continue
        return truncate_output(code_search.search(documents, query))