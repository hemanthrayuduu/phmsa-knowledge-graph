from collections import Counter
from datetime import date

import pandas as pd

from phmsa_kg.snapshot.orders import fetch_orders, order_links, select_sample


def _cases(n_by_region):
    rows = [{"CPF_Number": f"{region[:1]}{i:03d}", "Region": region, "Final_Order_Ind": "Yes", "Consent_Order_Ind": "",
             "Cited_Regulations": "195.402(a)"} for region, n in n_by_region.items() for i in range(n)]
    rows.append({"CPF_Number": "X999", "Region": "Western", "Final_Order_Ind": "", "Consent_Order_Ind": "",
                 "Cited_Regulations": "195.402(a)"})
    rows.append({"CPF_Number": "Y999", "Region": "Western", "Final_Order_Ind": "Yes", "Consent_Order_Ind": "",
                 "Cited_Regulations": "49 U.S.C. 60118"})
    return pd.DataFrame(rows)


def test_sample_is_proportional_and_stable():
    cases = _cases({"Western": 50, "Central": 30, "Eastern": 20})
    sample = select_sample(cases, size=10)[:10]
    assert Counter(cpf[0] for cpf in sample) == {"W": 5, "C": 3, "E": 2}
    assert sample == select_sample(cases, size=10)[:10] and not {"X999", "Y999"} & set(select_sample(cases, size=10))


_DOCUMENTS = "https://primis.phmsa.dot.gov/enforcement-documents/32021059NOPV/32021059NOPV_"
PAGE = (f'<a href="{_DOCUMENTS}Closure Letter_08082023_(21-200404)_text.pdf">'
        f'<a href="{_DOCUMENTS}Final Order_08302022_(21-200404).pdf">'
        f'<a href="{_DOCUMENTS}Final Order_08302022_(21-200404)_text.pdf">')


def test_order_links_keep_text_copies_of_orders():
    (doc,) = order_links(PAGE, "32021059NOPV")
    assert (doc.doc_type, doc.date, doc.url.endswith("_text.pdf")) == ("Final Order", date(2022, 8, 30), True)


def test_order_links_accept_the_older_link_shape():
    documents = "https://primis.phmsa.dot.gov/enforcement-documents/320051013/320051013_"
    page = (f'<a href="{documents}consent order_05122008_text.pdf">'  # no (id), and the type in lower case
            f'<a href="{documents}final order_05122008_text.pdf">'
            f'<a href="{documents}final order_03012007_text.pdf">'
            f'<a href="{documents}corrected final order_06012009_text.pdf">'
            f'<a href="{documents}Final Order_05122008.pdf">')  # not a text copy: left out
    docs = order_links(page, "320051013")
    assert [(doc.doc_type, doc.date) for doc in docs] == [
        ("Final Order", date(2009, 6, 1)), ("Final Order", date(2008, 5, 12)), ("Consent Order", date(2008, 5, 12)),
        ("Final Order", date(2007, 3, 1))]  # the kind of order, though the page may name it more fully
    assert docs[0].url.endswith("/320051013_corrected%20final%20order_06012009_text.pdf")
    assert docs[1].url.endswith("/320051013_final%20order_05122008_text.pdf")


def test_a_consent_agreement_and_order_is_a_consent_order():
    documents = "https://primis.phmsa.dot.gov/enforcement-documents/12025033NOPV/12025033NOPV_"
    closure_letter = "Region Closure Letter-Consent Agreement Termination_05192026_(08-121917S)_text.pdf"
    page = (f'<a href="{documents}Consent Agreement and Order_04212026_(22-259271)_text.pdf">'
            f'<a href="{documents}consent agreement and order_11302018_text.pdf">'  # older shape, lower case
            f'<a href="{documents}PCP_10172025_(22-259271)_text.pdf">'  # not an order
            f'<a href="{documents}{closure_letter}">')  # nor is a closure letter that names a consent agreement
    docs = order_links(page, "12025033NOPV")
    assert [(doc.doc_type, doc.date) for doc in docs] == [
        ("Consent Order", date(2026, 4, 21)), ("Consent Order", date(2018, 11, 30))]
    assert docs[0].url.endswith("/12025033NOPV_Consent%20Agreement%20and%20Order_04212026_(22-259271)_text.pdf")


def test_a_case_without_an_order_gives_its_seat_to_the_next(tmp_path):
    cases = _cases({"Western": 3})
    first, second = select_sample(cases, size=1)[:2]

    def get(url):
        if url.endswith(first):
            return b"<html>no documents</html>"
        if "enforcement-data/case/" in url:
            return PAGE.replace("32021059NOPV", url.rsplit("/", 1)[1]).encode()
        return b"Item 1: The Notice alleged that Respondent violated 49 C.F.R. 195.402(a)"

    docs = fetch_orders(tmp_path, cases, size=1, get=get, to_text=bytes.decode)
    assert [d.cpf for d in docs] == [second] and (tmp_path / f"final_orders_sample/{second}.txt").exists()


def test_a_rerun_replaces_the_sample_instead_of_adding_to_it(tmp_path):
    out = tmp_path / "final_orders_sample"
    out.mkdir()
    (out / "OLD001.txt").write_text("a text from an earlier run")
    (out / "manifest.csv").write_text("cpf\nOLD001\n")

    def get(url):
        if "enforcement-data/case/" in url:
            return PAGE.replace("32021059NOPV", url.rsplit("/", 1)[1]).encode()
        return b"Item 1: The Notice alleged that Respondent violated 49 C.F.R. 195.402(a)"

    (doc,) = fetch_orders(tmp_path, _cases({"Western": 3}), size=1, get=get, to_text=bytes.decode)
    assert sorted(path.name for path in out.iterdir()) == sorted([f"{doc.cpf}.txt", "manifest.csv"])
    assert "OLD001" not in (out / "manifest.csv").read_text()
