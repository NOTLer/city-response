FROM python:3.12-alpine
ARG SERVICE_ROLE=gateway
ENV ROLE=${SERVICE_ROLE} PYTHONUNBUFFERED=1
WORKDIR /app
COPY app.py ui.html ./
RUN adduser -D app && mkdir /data && chown app /data
USER app
CMD ["python", "app.py"]
