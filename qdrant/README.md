# Qdrant

The main `docker-compose.yml` runs a single persistent `qdrant/qdrant:v1.12.4`
node:

- HTTP: `http://localhost:6333`, gRPC: `6334`
- Storage: the `qdrant_data` Docker volume (survives restarts)
- Collection: `insurance_policies`, 384-dimensional cosine vectors, payload
  indexes on `doc_id`, `source`, `sha256` and `title`
- UI: `http://localhost:6333/dashboard`

The application creates the collection on startup
(`services/common/qdrant_store.py`). When `QDRANT_CLUSTER_ENABLED=true`, it also
passes `QDRANT_SHARD_NUMBER` and `QDRANT_REPLICATION_FACTOR` to Qdrant.

## Optional sharding/replication demo

`cluster/docker-compose.cluster.yml` starts a 3-node Qdrant cluster. See
[cluster/README.md](cluster/README.md) for the node ports, bootstrap command,
and how to point the application at the cluster.

```bash
docker compose -f qdrant/cluster/docker-compose.cluster.yml up -d
curl -s http://localhost:6333/cluster
```
