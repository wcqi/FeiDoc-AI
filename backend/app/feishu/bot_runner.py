"""Feishu Bot runner using official lark-oapi WebSocket long connection mode."""

from __future__ import annotations

import logging
import sys
from concurrent.futures import ThreadPoolExecutor

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    P2ImMessageReceiveV1,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)
from qdrant_client import QdrantClient

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.feishu.message_handler import FeishuMessageService
from app.services.llm import OpenAIChatStreamer
from app.services.rag.embeddings import OpenAIQueryEmbedder
from app.services.rag.retriever import HybridRetriever

logger = logging.getLogger(__name__)


def _reply_card(client: lark.Client, message_id: str, card_json: str) -> None:
    req = (
        ReplyMessageRequest.builder()
        .message_id(message_id)
        .request_body(
            ReplyMessageRequestBody.builder()
            .msg_type("interactive")
            .content(card_json)
            .build()
        )
        .build()
    )
    resp = client.im.v1.message.reply(req)
    if not resp.success():
        logger.error(
            "Failed to reply Feishu message %s: code=%s, msg=%s",
            message_id,
            resp.code,
            resp.msg,
        )


def run_feishu_bot() -> None:
    settings = get_settings()
    setup_logging(debug=settings.app_debug)

    if not settings.feishu_app_id or not settings.feishu_app_secret:
        logger.error("FEISHU_APP_ID and FEISHU_APP_SECRET must be configured in .env")
        sys.exit(1)

    qdrant = QdrantClient(
        url=f"http://{settings.qdrant_host}:{settings.qdrant_http_port}",
        api_key=settings.qdrant_api_key.strip() or None,
    )
    retriever = HybridRetriever(
        client=qdrant,
        embed_query=OpenAIQueryEmbedder(),
        collection_name=settings.qdrant_collection,
    )
    llm = OpenAIChatStreamer()
    service = FeishuMessageService(retriever=retriever, llm=llm)

    api_client = (
        lark.Client.builder()
        .app_id(settings.feishu_app_id)
        .app_secret(settings.feishu_app_secret)
        .log_level(lark.LogLevel.INFO)
        .build()
    )
    executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="feishu-qa")

    def _process_event(open_id: str, chat_id: str, message_id: str, content: str) -> None:
        result = service.handle_text_message(
            open_id=open_id,
            chat_id=chat_id,
            message_id=message_id,
            raw_content=content,
        )
        if not result.skipped and result.card_json:
            _reply_card(api_client, message_id, result.card_json)

    def on_message_receive(data: P2ImMessageReceiveV1) -> None:
        event = data.event
        if event is None or event.message is None or event.sender is None:
            return
        if event.message.message_type != "text":
            logger.info("Ignoring non-text Feishu message type=%s", event.message.message_type)
            return

        open_id = getattr(event.sender.sender_id, "open_id", "") or ""
        chat_id = event.message.chat_id or ""
        message_id = event.message.message_id or ""
        content = event.message.content or ""

        # Offload RAG & LLM work so WS event loop returns ACK within Feishu's 3s window
        executor.submit(_process_event, open_id, chat_id, message_id, content)

    event_handler = (
        lark.EventDispatcherHandler.builder(
            settings.feishu_encrypt_key or "",
            settings.feishu_verify_token or "",
        )
        .register_p2_im_message_receive_v1(on_message_receive)
        .build()
    )

    ws_client = lark.ws.Client(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.INFO,
    )
    logger.info("Starting FeiDoc AI Feishu WebSocket Bot (app_id=%s)...", settings.feishu_app_id)
    ws_client.start()


if __name__ == "__main__":
    run_feishu_bot()
