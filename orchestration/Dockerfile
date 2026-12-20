# Airflow plus the pipeline. Build from the project root (docker compose does).
FROM apache/airflow:3.4.1-python3.12

# The pipeline's dependencies live in their own virtualenv, apart from Airflow's.
USER root
RUN mkdir -p /opt/quantstream/data && chown -R airflow:root /opt/quantstream
USER airflow
COPY requirements.txt /opt/quantstream/
RUN /usr/python/bin/python3 -m venv /opt/quantstream/venv \
    && /opt/quantstream/venv/bin/pip install --no-cache-dir -r /opt/quantstream/requirements.txt

# For the workflow tests only.
RUN pip install --no-cache-dir "pytest>=8"

COPY sql /opt/quantstream/sql
COPY src /opt/quantstream/src
COPY orchestration/dags /opt/airflow/dags
COPY orchestration/tests /opt/airflow/tests
