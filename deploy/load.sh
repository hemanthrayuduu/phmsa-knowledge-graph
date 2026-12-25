#!/bin/bash
# Load the graph for the image, without the log of its own loading: 256 MB that a visitor would wait for. Neo4j drops the
# log itself when it stops. The build stops if the records before and after differ, or the store isn't consistent.
set -euo pipefail

neo4j-admin database load neo4j --from-path=/dump 2>&1 | tail -1
sed -i -E '/^(db\.tx_log\.|dbms\.security\.auth_enabled|server\.memory\.)/d' conf/neo4j.conf
cat >> conf/neo4j.conf <<'SETTINGS'
db.tx_log.preallocate=false
db.tx_log.rotation.size=1m
db.tx_log.rotation.retention_policy=keep_none
dbms.security.auth_enabled=false
server.memory.heap.max_size=600m
server.memory.pagecache.size=200m
SETTINGS

ask() { cypher-shell --format plain "$1"; }
records() { ask 'MATCH (n) RETURN count(n)'; ask 'MATCH ()-[r]->() RETURN count(r)'; ask 'SHOW INDEXES YIELD name, state RETURN name, state ORDER BY name'; }

start() {
  neo4j start > /dev/null
  for _ in $(seq 90); do ask 'RETURN 1' > /dev/null 2>&1 && return; sleep 1; done
  echo "Neo4j didn't start" >&2; exit 1
}

start
before=$(records)
# The log is full, so a write opens a new one. Once that holds a few changes, the stop drops the old one.
for _ in 1 2; do
  made=$(ask 'CREATE (n) RETURN elementId(n)' | tail -1)
  ask "MATCH (n) WHERE elementId(n) = $made DELETE n"
done
neo4j stop > /dev/null
start
[ "$before" = "$(records)" ]
neo4j stop > /dev/null
neo4j-admin database check neo4j 2>&1 | tail -1
[ "$(du -sm /data/transactions/neo4j | cut -f1)" -lt 10 ]
echo "records and links: $(echo "$before" | grep -E '^[0-9]+$' | tr '\n' ' ')"
mkdir /graph
mv /data/databases /data/transactions /graph/
rm -rf /graph/databases/system /graph/transactions/system  # made anew, with its own password, when the container starts
du -sm /graph
