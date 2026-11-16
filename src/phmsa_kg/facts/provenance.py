"""PROV-O provenance for a build's named graphs: the build that wrote them, and the snapshot sources they come from."""

from __future__ import annotations

from datetime import UTC, datetime

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import PROV

from phmsa_kg.config import ID, ONT
from phmsa_kg.ids import build_iri, snapshot_source_iri
from phmsa_kg.snapshot.verify import Snapshot

KG = Namespace(ONT)  # as in facts.rdf, which imports this module

# The snapshot sources each named graph is built from. The ontology and the provenance come from the code alone.
SOURCES: dict[str, tuple[str, ...]] = {
    "phmsa-incidents": ("phmsa-incidents",),
    "phmsa-enforcement": ("phmsa-enforcement",),
    "phmsa-annual-reports": ("phmsa-annual-reports",),
    "ecfr": ("ecfr", "ecfr-versions"),  # today's text, and the dated wordings of each section
    "ids": ("phmsa-incidents", "phmsa-enforcement", "phmsa-annual-reports"),  # operators are named from all three
    "vocabularies": ("phmsa-incidents", "phmsa-enforcement"),  # the causes, and the violation categories
    "derived": ("phmsa-incidents",),  # the significance rules read the incidents
    "answer-key": ("phmsa-incidents",),  # PHMSA's own flag, from the same sheets
    "order-outcomes": ("final-orders-sample",),  # the maintainer read these orders, and labeled each violation
    "extraction": ("phmsa-incidents",),  # a model read these incidents' narratives
}
DECIDERS = {"order-outcomes": ("maintainer-hand-labels", "The maintainer's hand labels of the sampled orders"),
            "extraction": ("claude-haiku-5-5", "claude-haiku-5-5, reading the narratives")}


def provenance(snapshot: Snapshot, build_id: str, commit: str, graph_iris: dict[str, str],
               started: datetime | None = None) -> Graph:
    """The build as a kg:Build (a prov:Activity) with its start, snapshot tag and code commit; each named graph in
    `graph_iris` (name: IRI) as a prov:Entity the build generated, derived from its snapshot sources; and each of those
    sources as a prov:Entity with the date its data is as of. `started` is now when not given."""
    g = Graph()
    g.bind("prov", PROV)
    g.bind("kg", KG)
    build = URIRef(build_iri(build_id))
    g.add((build, RDF.type, KG.Build))
    g.add((build, PROV.startedAtTime, Literal((started or datetime.now(UTC)).replace(microsecond=0))))
    g.add((build, KG.snapshotTag, Literal(snapshot.tag)))
    g.add((build, KG.codeCommit, Literal(commit)))
    for name, iri in graph_iris.items():
        graph = URIRef(iri)
        g.add((graph, RDF.type, PROV.Entity))
        g.add((graph, PROV.wasGeneratedBy, build))
        if name in DECIDERS:  # who decided what the graph says: PROV-O attribution
            key, label = DECIDERS[name]
            agent = URIRef(f"{ID}agent/{key}")
            g.add((agent, RDF.type, PROV.Agent))
            g.add((agent, RDFS.label, Literal(label)))
            g.add((graph, PROV.wasAttributedTo, agent))
        for source in SOURCES.get(name, ()):
            entity = URIRef(snapshot_source_iri(snapshot.tag, source))
            g.add((entity, RDF.type, PROV.Entity))
            g.add((entity, KG.asOf, Literal(snapshot.sources[source].as_of)))
            g.add((graph, PROV.wasDerivedFrom, entity))
    return g
