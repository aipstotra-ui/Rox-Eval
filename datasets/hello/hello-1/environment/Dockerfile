FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN pip install --no-cache-dir "pydantic>=2.7" "mcp>=1.0,<2" "openai>=1.40"
COPY rub /app/rub
COPY env /app/env
ENV PYTHONPATH=/app
WORKDIR /app
RUN mkdir -p /logs/agent /app/output && chmod -R a+rwX /logs /app/output
