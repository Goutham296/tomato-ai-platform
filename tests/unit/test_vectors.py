from app.services.vectors import embed, similarity


def test_vectors():
    assert abs(similarity(embed("hello world"), embed("hello world")) - 1) < 1e-9
