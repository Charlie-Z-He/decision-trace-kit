"""经本机 Claude Code 命令行调小模型的匹配器示例（不需要 API key，走命令行自己的登录）。

请求极简：不给任何工具、不读设置文件和钩子、不接 MCP、不存会话；固定的系统提示放 --system-prompt，
可被提示缓存复用；只有可变部分走标准输入。

接法（CommandMatcher 会把 {request} {result} 换成绝对路径）：
    python -m dtk --config dtk.json fulltext expand --jobs jobs.json \
        --matcher "command:python examples/matchers/claude_cli.py {request} {result}"

命令行程序取环境变量 DTK_CLAUDE_BIN，没有就用 PATH 上的 claude；模型取 DTK_CLAUDE_MODEL，默认 claude-haiku-5-5。
请求是 JSON（schema fulltext-expand-v1：system＋input）时分开传；否则整段文本作为输入。
回复不是 JSON 对象就不写结果文件（调用方按“未完成”处理）。结果里附 "_usage"：token 用量与时延。
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main(request_path, result_path):
    text = Path(request_path).read_text(encoding="utf8")
    system, prompt = None, text
    try:
        req = json.loads(text)
        if isinstance(req, dict) and "system" in req:
            system, prompt = req["system"], req["input"]
    except json.JSONDecodeError:
        pass
    cmd = [os.environ.get("DTK_CLAUDE_BIN", "claude"), "-p", "--model", os.environ.get("DTK_CLAUDE_MODEL", "claude-haiku-5-5"),
           "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
           "--output-format", "json"]
    if system:
        cmd += ["--system-prompt", system]
    started = time.time()
    hide = {}
    if os.name == "nt":             # 后台调用：不弹控制台窗口
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        hide = {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": info}
    run = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf8",
                         timeout=float(os.environ.get("DTK_CLAUDE_TIMEOUT", "60")), **hide)
    try:
        envelope = json.loads(run.stdout)
        reply = envelope.get("result", "")
        result = json.loads(reply[reply.find("{"): reply.rfind("}") + 1])
    except (json.JSONDecodeError, AttributeError):
        print("未完成：回复不是 JSON", run.stderr[-300:], file=sys.stderr)
        return 2
    if not isinstance(result, dict):
        return 2
    usage = envelope.get("usage") or {}
    result["_usage"] = {"input": usage.get("input_tokens"), "cache_write": usage.get("cache_creation_input_tokens"),
                        "cache_read": usage.get("cache_read_input_tokens"), "output": usage.get("output_tokens"),
                        "api_ms": envelope.get("duration_api_ms"), "wall_s": round(time.time() - started, 2),
                        "cost_usd": envelope.get("total_cost_usd")}
    Path(result_path).parent.mkdir(parents=True, exist_ok=True)
    Path(result_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
