"""接真实小模型的匹配器示例（Claude Haiku 5.5，经 Anthropic 官方 Python SDK）。

本脚本是可选示例，不在测试里运行，也是本仓库唯一需要第三方包的地方：
    pip install anthropic
凭据由 SDK 从环境解析（ANTHROPIC_API_KEY，或 `ant auth login` 的配置）。

接法（CommandMatcher 会把 {request} {result} 换成绝对路径）：
    python -m dtk --config dtk.json dispatch run-matcher --root <派工根> --order <单号> \
        --matcher "command:python examples/matchers/anthropic_messages.py {request} {result}"

脚本只做三件事：读纯文本请求 → 让模型只回一个 JSON 对象 → 原样写入结果路径。
校验编号、剔除坏编号、套用取代关系、生成附件都由 dtk 完成，不要在这里做。
不能确定完成时（拒答、截断、不是 JSON）就不写结果文件：派工流程会按“未完成”补跑一次，
仍失败则给出“匹配待办”附件，而不会把它当成零选件。
"""
import json
import sys
from pathlib import Path

import anthropic

MODEL = "claude-haiku-5-5"


def main(request_path, result_path):
    text = Path(request_path).read_text(encoding="utf8")
    client = anthropic.Anthropic()
    message = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        output_config={"effort": "low"},  # 选件是检索判断，低档足够；按实测再调
        messages=[{"role": "user", "content": text + "\n\n只输出结果 JSON 对象本身，不要任何其它文字。"}],
    )
    if message.stop_reason != "end_turn":
        print("未完成：stop_reason=" + str(message.stop_reason), file=sys.stderr)
        return 2
    reply = "".join(block.text for block in message.content if block.type == "text").strip()
    if reply.startswith("```"):
        reply = reply.strip("`").removeprefix("json").strip()
    try:
        result = json.loads(reply)
    except json.JSONDecodeError:
        print("未完成：回复不是 JSON", file=sys.stderr)
        return 2
    Path(result_path).parent.mkdir(parents=True, exist_ok=True)
    Path(result_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    print(f"已写结果；输入 {message.usage.input_tokens} token，输出 {message.usage.output_tokens} token", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
