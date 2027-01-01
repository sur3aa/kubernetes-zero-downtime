FROM python:3.13-slim
COPY app.py customers.py /app/
USER 10001
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/app.py"]
