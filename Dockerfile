FROM python:3.12-slim

WORKDIR /srv/cmms
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 CMMS_DB=/srv/cmms/data/cmms.db

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY templates ./templates
COPY scripts ./scripts

RUN mkdir -p /srv/cmms/data
EXPOSE 8950

# Seed only when the volume is empty, so a restart never touches real data.
CMD ["sh", "-c", "python -c \"from app import db; c=db.connect(); db.init(c); n=c.execute('select count(*) from facility').fetchone()[0]; exit(0 if n else 1)\" || python -m app.seed; exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8950"]
