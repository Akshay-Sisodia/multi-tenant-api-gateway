import pytest


@pytest.fixture
def tenant_id():
    return "test-tenant-1"


@pytest.fixture
def user_id():
    return "test-user-1"


@pytest.fixture
def sample_prompt():
    return "What is the capital of France?"


@pytest.fixture
def sample_body():
    return {
        "model": "gpt-4",
        "messages": [{"role": "user", "content": "What is the capital of France?"}],
        "stream": True,
        "temperature": 0.7,
        "max_tokens": 1000,
    }


@pytest.fixture
def sample_response():
    return {
        "id": "chatcmpl-123",
        "object": "chat.completion",
        "created": 1677652288,
        "model": "gpt-4",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "The capital of France is Paris.",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 7,
            "total_tokens": 17,
        },
    }
