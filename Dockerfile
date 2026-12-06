# Runs on Hugging Face Spaces (Docker), Render, Railway, Fly or any VPS.
# Hugging Face uses port 7860; Render and others pass $PORT.
FROM python:3.12-slim
RUN useradd -m -u 1000 app
WORKDIR /app
COPY pyproject.toml ./
COPY wa_agent ./wa_agent
RUN pip install --no-cache-dir . && pip uninstall -y whatsapp-ai-agent
COPY data/business.json ./data/business.json
COPY businesses ./businesses
RUN mkdir -p /app/runtime && chown -R app /app/runtime
USER app
ENV DB_PATH=/app/runtime/agent.db \
    ENABLE_TRY=1 \
    PORT=7860
EXPOSE 7860
CMD ["sh", "-c", "python -m wa_agent --host 0.0.0.0 --port ${PORT}"]
