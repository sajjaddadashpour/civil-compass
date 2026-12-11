FROM python:3.12-slim
WORKDIR /app
COPY . .
ENV DATA_DIR=/data PORT=8080
EXPOSE 8080
CMD ["python3", "server.py"]
