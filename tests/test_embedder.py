import pytest


class TestONNXEmbedder:
    @pytest.mark.asyncio
    async def test_embed_returns_vector(self):
        from src.gateway.embedding.onnx_embedder import ONNXEmbedder

        embedder = ONNXEmbedder()
        embedding = await embedder.embed("Hello world")

        assert embedding is not None
        assert len(embedding) > 0
        assert isinstance(embedding, list)
        assert all(isinstance(v, float) for v in embedding)

    @pytest.mark.asyncio
    async def test_embed_batch(self):
        from src.gateway.embedding.onnx_embedder import ONNXEmbedder

        embedder = ONNXEmbedder()
        texts = ["Hello", "World", "Test"]
        embeddings = await embedder.embed_batch(texts)

        assert len(embeddings) == 3
        assert all(len(e) > 0 for e in embeddings)

    @pytest.mark.asyncio
    async def test_deterministic_embedding(self):
        from src.gateway.embedding.onnx_embedder import ONNXEmbedder

        embedder = ONNXEmbedder()

        e1 = await embedder.embed("Same text")
        e2 = await embedder.embed("Same text")

        assert e1 == e2

    @pytest.mark.asyncio
    async def test_different_texts_different_embeddings(self):
        from src.gateway.embedding.onnx_embedder import ONNXEmbedder

        embedder = ONNXEmbedder()

        e1 = await embedder.embed("Text A")
        e2 = await embedder.embed("Text B")

        assert e1 != e2
