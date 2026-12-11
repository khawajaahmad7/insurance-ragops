# Qdrant cluster (sharding + replication) — optional demonstration

The default Compose stack runs a single Qdrant node. This folder contains a
3-node cluster for the assignment's sharding/replication demonstration.

## Start the cluster

```bash
docker compose -f qdrant/cluster/docker-compose.cluster.yml up -d
docker compose -f qdrant/cluster/docker-compose.cluster.yml ps
```

HTTP endpoints:

| Node | HTTP | P2P |
|------|------|-----|
| `qdrant-node1` | <http://localhost:6333> | 6335 |
| `qdrant-node2` | <http://localhost:6334> | 6336 |
| `qdrant-node3` | <http://localhost:6337> | 6338 |

Check cluster membership:

```bash
curl -s http://localhost:6333/cluster
```

## Point the application at the cluster

The app enables collection-level sharding/replication when
`QDRANT_CLUSTER_ENABLED=true` (`services/common/qdrant_store.py`):

```bash
QDRANT_URL=http://<reachable-node>:6333 \
QDRANT_CLUSTER_ENABLED=true \
QDRANT_SHARD_NUMBER=3 \
QDRANT_REPLICATION_FACTOR=2 \
docker compose up -d
```

- **Docker Desktop:** the host is reachable from containers as
  `host.docker.internal`, e.g. `QDRANT_URL=http://host.docker.internal:6333`.
  Because the cluster is on a different Compose network, expose nodes on the host
  (already done via `ports`) and use that hostname.
- **Linux:** create a shared external network and attach both stacks:

  ```bash
  docker network create ragops-shared
  # add `external: true, name: ragops-shared` to both compose files
  # then use QDRANT_URL=http://qdrant-node1:6333
  ```

## Replication semantics

- With `replication_factor=2`, each shard has two replicas; reads continue while
  one replica is unavailable, subject to Qdrant's consistency settings.
- Sharding (`shard_number=3`) splits the collection across nodes for horizontal
  capacity.
- Single-node deployments must keep `QDRANT_REPLICATION_FACTOR=1`; Qdrant rejects
  replication > 1 without a cluster.

## Verification

1. Ingest the sample corpus with the app pointed at the cluster.
2. Read `GET /collections/insurance_policies/cluster` from any node to confirm
   shard placement and replicas.
3. Stop one node (`docker stop <container>`) and repeat queries; retrieval should
   succeed while replication/consistency permit.
4. Restart the node and confirm recovery.

The application writes the same payload schema and deterministic point IDs as
the single-node deployment, so all evaluation scripts work unchanged.
