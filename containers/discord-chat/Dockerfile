FROM python:3.12.15-slim-bookworm@sha256:54c85f3c47607a77f32adec749d3c81d1348bf25833671f512b26a9b6d778cb3 AS runtime
WORKDIR /opt/docich
COPY requirements-discord.txt ./requirements-discord.txt
RUN python -m pip install --no-cache-dir -r requirements-discord.txt \
    && mkdir -p /var/lib/docich-discord \
    && chown 65532:65532 /var/lib/docich-discord \
    && chmod 0700 /var/lib/docich-discord
COPY src/docich/__init__.py src/docich/discord_chat.py src/docich/discord_memory.py ./src/docich/
COPY src/docich/llm/__init__.py src/docich/llm/direct_http.py ./src/docich/llm/
COPY src/docich/reply_routing.py src/docich/reply_research.py \
     src/docich/reply_research_bridge.py src/docich/reply_research_api.py src/docich/reply_research_egress.py \
     src/docich/reply_research_web.py src/docich/reply_research_diagnostic.py ./src/docich/
COPY src/docich/semantic_decision/ ./src/docich/semantic_decision/
COPY src/docich/comment/prompts/comment_persona_main.md ./src/docich/comment/prompts/comment_persona_main.md
COPY containers/discord-chat/volume.py /opt/docich/volume.py
ENV PYTHONPATH=/opt/docich/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOME=/tmp DOCICH_DISCORD_MEMORY_DIR=/var/lib/docich-discord \
    DOCICH_DISCORD_ENABLED=0 DOCICH_ALLOW_REAL_AI=0 \
    DOCICH_REPLY_ROUTING_ENABLED=0 DOCICH_REPLY_RESEARCH_ENABLED=0
USER 65532:65532
ENTRYPOINT ["python", "-m", "docich.discord_chat"]

FROM runtime AS test
USER root
COPY requirements-discord.txt ./requirements-discord.txt
COPY requirements-screen.txt ./requirements-screen.txt
COPY requirements-twica-overlay.txt ./requirements-twica-overlay.txt
COPY requirements-test.txt ./requirements-test.txt
RUN python -m pip install --no-cache-dir -r requirements-test.txt
COPY src/docich/hanjuku_family.py src/docich/hanjuku_reference.py \
     src/docich/hanjuku_egg_reference.py ./src/docich/
COPY src/docich/comment/__init__.py src/docich/comment/hanjuku_glossary.py ./src/docich/comment/
COPY src/docich/comment_classifier/__init__.py src/docich/comment_classifier/heuristic.py \
     src/docich/comment_classifier/prompt_feedback.py \
     src/docich/comment_classifier/active_game.py \
     src/docich/comment_classifier/jev.py src/docich/comment_classifier/screen.py \
     src/docich/comment_classifier/reply_route.py ./src/docich/comment_classifier/
COPY scripts/comment_reply_routing_live_canary.py ./scripts/comment_reply_routing_live_canary.py
COPY scripts/reply_routing_live_canary.py ./scripts/reply_routing_live_canary.py
COPY tests/test_discord_chat.py tests/test_discord_memory.py tests/test_discord_container.py ./tests/
COPY tests/test_reply_routing.py tests/test_reply_research.py tests/test_reply_research_web.py ./tests/
COPY tests/test_reply_research_diagnostic.py tests/test_reply_research_api.py ./tests/
COPY tests/fixtures/reply_routing_canary.json ./tests/fixtures/reply_routing_canary.json
COPY tests/fixtures/reply_evidence_source_contrasts.json ./tests/fixtures/reply_evidence_source_contrasts.json
COPY docs/evidence/reply-routing-canary-2026-10-04.json ./docs/evidence/reply-routing-canary-2026-10-04.json
USER 65532:65532
ENTRYPOINT ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp=/tmp/discord-pytest", "tests"]
