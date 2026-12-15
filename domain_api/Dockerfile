FROM python:3.12.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY domain_api/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY domain_api /app/domain_api
COPY sql/002_domain.sql /app/sql/002_domain.sql
COPY data/service_state.json /app/data/service_state.json
CMD ["uvicorn", "domain_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
