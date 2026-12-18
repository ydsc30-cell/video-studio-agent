"""维护文档契约：相对链接存在，关键CLI参数与真实工具一致。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_FILES = [ROOT / "README.md", ROOT / "AGENTS.md", ROOT / "tools/README.md"]
DOC_FILES += sorted((ROOT / "docs").glob("*.md"))
DOC_FILES += sorted((ROOT / "playbooks").glob("*.md"))


class DocumentationContractTests(unittest.TestCase):
    def test_relative_markdown_links_exist(self):
        broken = []
        pattern = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
        for path in DOC_FILES:
            text = path.read_text(encoding="utf-8")
            for raw in pattern.findall(text):
                target = raw.strip().strip("<>").split("#", 1)[0]
                if not target or re.match(r"^[a-z]+://|^mailto:", target, re.I):
                    continue
                target = target.replace("%20", " ")
                resolved = (path.parent / target).resolve()
                if not resolved.exists():
                    broken.append(f"{path.relative_to(ROOT)} -> {target}")
        self.assertEqual(broken, [], "失效相对链接:\n" + "\n".join(broken))

    def test_documented_image_cli_flags_exist(self):
        allowed = {
            "image_to_video.py": {"--job", "--version", "--preview", "--replace-delivered"},
            "image_edit.py": {"--job", "--version", "--preview", "--replace-delivered"},
        }
        bad = []
        for path in DOC_FILES:
            for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for tool, flags in allowed.items():
                    if tool not in line or "--job" not in line:
                        continue
                    used = set(re.findall(r"--[a-z][a-z0-9-]*", line))
                    unknown = used - flags
                    if unknown:
                        bad.append(f"{path.relative_to(ROOT)}:{line_no} {tool} {sorted(unknown)}")
        self.assertEqual(bad, [], "文档使用工具不存在或任务模式禁止的参数:\n" + "\n".join(bad))

    def test_no_current_timeline_json_term_and_tool_examples_exist(self):
        stale = [str(path.relative_to(ROOT)) for path in DOC_FILES
                 if "timeline.json" in path.read_text(encoding="utf-8")]
        self.assertEqual(stale, [], "当前流程仍出现 timeline.json: " + ", ".join(stale))
        missing = []
        pattern = re.compile(r"tools[\\/]([A-Za-z0-9_]+\.py)")
        for path in DOC_FILES:
            for tool in pattern.findall(path.read_text(encoding="utf-8")):
                if not (ROOT / "tools" / tool).is_file():
                    missing.append(f"{path.relative_to(ROOT)} -> tools/{tool}")
        self.assertEqual(missing, [], "文档命令引用不存在工具:\n" + "\n".join(sorted(set(missing))))


if __name__ == "__main__":
    unittest.main()
