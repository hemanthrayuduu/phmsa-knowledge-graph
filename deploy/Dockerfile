# A hosted copy of the planner page in one container: the page, and a read-only Neo4j that only the page can reach.
# deploy/README.md says how to make the files in deploy/build first. The image holds no secret: an API key, if visitors
# may ask questions, is given to the container when it starts.

# The load runs on the building machine's own processor; a Neo4j store is the same on every platform.
FROM --platform=$BUILDPLATFORM neo4j:5.26-community AS loaded
COPY deploy/build/neo4j.dump /dump/neo4j.dump
RUN neo4j-admin database load neo4j --from-path=/dump \
 && mkdir /graph && mv /data/databases /data/transactions /graph/

FROM neo4j:5.26-community AS server

FROM python:3.12-slim
RUN useradd --uid 10001 --create-home app
COPY --from=server /opt/java/openjdk /opt/java/openjdk
COPY --from=server --chown=app:app /var/lib/neo4j/bin /opt/neo4j/bin
COPY --from=server --chown=app:app /var/lib/neo4j/lib /opt/neo4j/lib
COPY --from=server --chown=app:app /var/lib/neo4j/conf /opt/neo4j/conf
COPY --from=server /var/lib/neo4j/LICENSE.txt /var/lib/neo4j/LICENSES.txt /var/lib/neo4j/NOTICE.txt /opt/neo4j/
COPY deploy/neo4j.conf /tmp/hosted.conf
# Neo4j refuses a setting given twice, so each one here replaces the image's own.
RUN sed -n 's/^\([a-z_.]*\)=.*/\1/p' /tmp/hosted.conf | while read -r name; do sed -i "/^${name}=/d" /opt/neo4j/conf/neo4j.conf; done \
 && cat /tmp/hosted.conf >> /opt/neo4j/conf/neo4j.conf && rm /tmp/hosted.conf \
 && install -d -o app -g app /opt/neo4j /opt/neo4j/run /opt/neo4j/logs /opt/neo4j/import /opt/neo4j/plugins

ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
WORKDIR /srv/phmsa-kg
COPY requirements.lock pyproject.toml README.md LICENSE ./
# The lock file also pins the test tools, so it is used as constraints: only what the page needs is installed. The code
# comes after the libraries, so that a change to it doesn't install them again.
RUN mkdir -p src/phmsa_kg && touch src/phmsa_kg/__init__.py && pip install -c requirements.lock -e '.[agents,app]' \
 && install -d -o app -g app data/cache
COPY --from=loaded --chown=app:app /graph /graph
COPY ontology ./ontology
COPY queries ./queries
COPY deploy/build/rules ./data/build
COPY .streamlit ./.streamlit
COPY src ./src
RUN python -m compileall -q src
COPY deploy/start.py deploy/serve.py ./deploy/
USER app
ENV JAVA_HOME=/opt/java/openjdk NEO4J_HOME=/opt/neo4j \
    PHMSA_KG_PUBLIC=1 PHMSA_KG_CACHE_DIR=/srv/phmsa-kg/data/cache
EXPOSE 8501
CMD ["python", "deploy/start.py"]
