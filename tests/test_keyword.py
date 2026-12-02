"""The keyword search and rank fusion of the hybrid baseline. Every text here is invented."""

from phmsa_kg.evaluation.keyword import BM25, fuse, words


def test_words_keep_section_report_and_date_numbers_whole():
    assert words("Was incident 20150128 on 2015-03-10 under 195.452(h)? The pre-1940 pipe.") == [
        "incident", "20150128", "2015-03-10", "under", "195.452", "h", "pre-1940", "pipe"]


def test_a_rare_exact_word_ranks_its_document_first():
    index = BM25([("a", "corrosion found on the pipe near a valve"), ("b", "report 20150128 corrosion on the pipe"),
                  ("c", "excavation damage to the pipe")])
    assert [key for key, _ in index.search("what happened in 20150128", 3)] == ["b"]
    ranked = index.search("corrosion pipe", 3)
    assert {key for key, _ in ranked[:2]} == {"a", "b"} and ranked[-1][0] == "c"
    assert index.search("nothing matches", 3) == [] and BM25([]).search("pipe", 3) == []


def test_fusion_rewards_a_key_both_rankings_hold():
    fused = fuse([["x", "y", "z"], ["w", "z"]], 3)
    assert [key for key, _ in fused] == ["z", "w", "x"]  # z is in both; w and x tie on rank 1, by key
    assert fused[0][1] == 1 / 63 + 1 / 62
