from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any


def build_answer_card(
    *,
    answer: str,
    sources: Sequence[str],
    dept_names: Sequence[str] = (),
    trace_id: str = "",
    template: str = "blue",
    title: str = "FeiDoc AI 知识库助手",
) -> str:
    """Build a Feishu interactive message card JSON string with answer, citations, and audit footer."""
    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": answer.strip() or "未生成有效回答。",
            },
        }
    ]

    if sources:
        source_lines = "\n".join(f"- {name}" for name in sources)
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**引用文档**\n{source_lines}",
                },
            }
        )

    footer_parts = ["已启用部门级权限预过滤"]
    if dept_names:
        footer_parts.append("可见部门：" + " / ".join(dept_names))
    if trace_id:
        footer_parts.append(f"Trace: {trace_id[:12]}")

    elements.append(
        {
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": " | ".join(footer_parts)}],
        }
    )

    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": template,
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": elements,
    }
    return json.dumps(card, ensure_ascii=False)


def build_unbound_user_card(open_id: str) -> str:
    message = (
        "您的飞书账号尚未绑定企业知识库权限。\n\n"
        f"请联系管理员在管理台为您绑定以下飞书 Open ID 并分配部门：\n`{open_id}`"
    )
    return build_answer_card(
        answer=message,
        sources=(),
        template="orange",
        title="账号未绑定权限",
    )


def build_no_access_card(*, dept_names: Sequence[str] = (), trace_id: str = "") -> str:
    return build_answer_card(
        answer="未找到相关资料或您无权查看。如确认需查阅其他部门文档，请联系管理员调整授权范围。",
        sources=(),
        dept_names=dept_names,
        trace_id=trace_id,
        template="grey",
        title="未找到授权资料",
    )
