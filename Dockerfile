FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY wa_agent ./wa_agent
COPY data/business.json ./data/business.json
RUN pip install --no-cache-dir .
ENV DB_PATH=/data/agent.db
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "wa_agent", "--host", "0.0.0.0", "--port", "8000"]
