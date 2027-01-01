FROM rclone/rclone:1.76.1 AS rclone
FROM python:3.12-alpine3.22
RUN apk add --no-cache ca-certificates tzdata
COPY --from=rclone /usr/local/bin/rclone /usr/local/bin/rclone
WORKDIR /app
COPY app.py auto_sync.py drive_policy.py drive_links.py /app/
COPY web /app/web
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8099
ENTRYPOINT ["python3", "/app/app.py"]
