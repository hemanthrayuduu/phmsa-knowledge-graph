# A hosted copy of the planner page

One container that anyone with the link can use. A visitor can open the answers the agents have already saved, or ask the agents a new question, and sees the records behind each answer as a graph. New questions cost money, so they are limited (below). Without an API key the page still works, with the saved answers only.

The container runs two programs, and stops when either one stops, so that the host starts it again:

- **The planner page**, with `PHMSA_KG_PUBLIC=1`: questions are limited, nothing a visitor asks is saved, and the maintainer's options are left out.
- **Neo4j 5.26 Community**, with the graph loaded and read-only. It listens inside the container only, with a password made up when the container first starts. It has no plugins: the saved analytics are in the graph already.

GraphDB is not part of it. The rule tools read the same rules files with rdflib instead, in about 110 MB of memory.

## What visitors may ask

| Limit | Amount | Where it is set |
|---|---|---|
| Questions for one visitor | 5 a day | `PER_VISITOR` in `src/phmsa_kg/agents/allowance.py` |
| Cost of one question | $0.10, then it is stopped | `PER_QUESTION` |
| Cost for all visitors | $1 a day | `PER_DAY` |
| Cost for all visitors | $10 a month | `PER_MONTH` |
| Questions at the same time | 2 | `AT_ONCE` in `src/phmsa_kg/agents/orchestrator.py` |

An ordinary question costs about half a cent, and a state's brief about 1 to 2 cents. A day is a UTC day.

The count is one small JSON document outside the container, which forgets everything when it stops. `PHMSA_KG_ALLOWANCE` says where: a file, or a blob in Azure Storage. It holds no question and no address: a visitor is a keyed hash, and the key changes each day. A question is counted at $0.10 before it starts and at its real cost when it ends. When the count can't be read, or there is no key, no question starts.

A visitor is an internet address, so people who share one share its five questions, and someone who changes address gets five more. The daily and monthly limits hold for everyone together. A spend limit on the API key's workspace is a second stop, outside the app.

**What the hosted graph leaves out:** the incident narratives, and any saved investigation that quotes one. A narrative is free text, and a name written without a title can remain in one ([data/README.md](../data/README.md)). The page never shows them, and a question about a report's wording finds nothing. `hosted_copy` copies the rest into a new database, since text deleted from a Neo4j database stays in its files for a time.

## Make the graph file and the rules files

With the project's Neo4j running and loaded (`make up`, `make demo-db`), copy it into an empty database and dump that:

```sh
docker volume create hosted-graph
docker run -d --name hosted-graph -p 127.0.0.1:17687:7687 -v hosted-graph:/data -e NEO4J_AUTH=none neo4j:5.26-community
HOSTED_COPY_SOURCE_PASSWORD=<your Neo4j password> \
  .venv/bin/python -m phmsa_kg.load.hosted_copy bolt://127.0.0.1:7687 bolt://127.0.0.1:17687
docker stop hosted-graph
mkdir -p deploy/build
docker run --rm -v hosted-graph:/data -v "$PWD/deploy/build:/dump" --entrypoint neo4j-admin neo4j:5.26-community \
  database dump neo4j --to-path=/dump --overwrite-destination=true
docker rm hosted-graph && docker volume rm hosted-graph
```

The copy prints what it left out, and stops if the counts don't match the source.

Then take the rules from the latest build:

```sh
build=$(cat data/build/latest.txt)
mkdir -p deploy/build/rules/$build/graphs
cp data/build/latest.txt deploy/build/rules/
cp data/build/$build/graphs.json data/build/$build/build.json deploy/build/rules/$build/
cp data/build/$build/graphs/{ecfr,vocabularies,ontology}.nt deploy/build/rules/$build/graphs/
```

## Build and test it on this machine

```sh
docker compose --env-file .env -f deploy/compose.yml up -d --build
open http://127.0.0.1:8502   # about half a minute after the start
docker compose -f deploy/compose.yml down
```

The compose file takes `ANTHROPIC_API_KEY` from `.env`, and live questions spend from it. It sets the limits planned for hosting: 1.5 processors and 3 GB. The container uses about 1.1 GB, and 1.3 GB with two questions running.

## Put it on Azure Container Apps

`azure-app.yaml` describes the app: at most one copy, and none when nobody is visiting. It runs in either type of environment, both billed by use. After a stop, an *express* one answered the next visitor in about 13 seconds, and a *standard* one (`WorkloadProfiles`) in 30 to 56, in five tries each. Only a standard one can have a custom domain, so with an express one, let the domain forward to the app's address. Name the type when you create it.

```sh
export LOCATION=canadacentral TAG=1.0.0-5 REGISTRY=<name>.azurecr.io STORAGE=<a storage account name nobody has>
docker buildx build --platform linux/amd64 -f deploy/Dockerfile --provenance=false . \
  --output type=image,name=$REGISTRY/phmsa-kg-hosted:$TAG,push=true,compression=zstd,force-compression=true,oci-mediatypes=true
az group create -n rg-phmsa-kg -l $LOCATION
az containerapp env create -n cae-phmsa-kg -g rg-phmsa-kg -l $LOCATION --environment-mode Express --logs-destination none
az identity create -n id-phmsa-kg-pull -g rg-phmsa-kg -l $LOCATION
az role assignment create --role AcrPull --scope <the registry's resource ID> \
  --assignee-object-id <the identity's principalId> --assignee-principal-type ServicePrincipal

# Where the count of questions is kept: one private container, which only the app's identity can open.
az storage account create -n $STORAGE -g rg-phmsa-kg -l $LOCATION --sku Standard_LRS --min-tls-version TLS1_2 \
  --allow-blob-public-access false --allow-shared-key-access false
az storage container-rm create -n allowance --storage-account $STORAGE -g rg-phmsa-kg
az role assignment create --role "Storage Blob Data Contributor" --scope <the container's resource ID> \
  --assignee-object-id <the identity's principalId> --assignee-principal-type ServicePrincipal

export PULL_IDENTITY_ID=<the identity's resource ID> PULL_IDENTITY_CLIENT_ID=<its clientId>
export ENVIRONMENT_ID=<the environment's resource ID>
export ANTHROPIC_API_KEY=$(sed -nE 's/^ANTHROPIC_API_KEY=[[:space:]]*([^[:space:]]+).*/\1/p' .env)
(umask 077; envsubst < deploy/azure-app.yaml > /tmp/azure-app.yaml)   # holds the API key
az containerapp create -n phmsa-planner -g rg-phmsa-kg --yaml /tmp/azure-app.yaml
rm /tmp/azure-app.yaml; unset ANTHROPIC_API_KEY
```

The command prints the public address. For a later version, push a new tag and run `az containerapp update` with the same file. The app stops about five minutes after the last visitor leaves, and the next visit then waits while it starts, and up to about 10 seconds more for the first page. An open tab counts as a visitor.

The app's own code can use the pull identity, so give that identity no role but the two above.

**A shorter address:** `pages/` is one small page that opens the app, published with GitHub Pages at https://hemanthrayuduu.github.io/phmsa-knowledge-graph/. It says what the app is, and stays on screen while a stopped app starts. If the app's address changes, change it in `pages/index.html`, commit, and publish the folder again:

```sh
git push origin "$(git subtree split --prefix deploy/pages):refs/heads/gh-pages"
```

**To use your own domain in a standard environment,** for example `pipelines.example.com`, add two records where the domain's DNS is kept:

| Type | Name | Value |
|---|---|---|
| CNAME | `pipelines` | the app's address, without `https://` |
| TXT | `asuid.pipelines` | the output of `az containerapp show -n phmsa-planner -g rg-phmsa-kg --query properties.customDomainVerificationId -o tsv` |

The CNAME must point straight at the app: a proxy in between, such as Cloudflare's, stops the certificate from being issued or renewed. Then add the domain, with a free certificate that Azure renews:

```sh
az containerapp hostname add -n phmsa-planner -g rg-phmsa-kg --hostname pipelines.example.com
az containerapp hostname bind -n phmsa-planner -g rg-phmsa-kg --hostname pipelines.example.com \
  --environment cae-phmsa-kg --validation-method CNAME
```

**To turn live questions off,** take the count's address away; the saved answers stay open:

```sh
az containerapp update -n phmsa-planner -g rg-phmsa-kg --remove-env-vars PHMSA_KG_ALLOWANCE
```

To take it all down, delete the resource group (`az group delete -n rg-phmsa-kg`), and the image from the registry.
