FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY web.py pulse.py telegram_notify.py line_notify.py .
COPY public ./public
ENV PULSE_CONFIG=/data PULSE_BIND=0.0.0.0 PYTHONDONTWRITEBYTECODE=1
CMD ["python","-u","web.py"]
