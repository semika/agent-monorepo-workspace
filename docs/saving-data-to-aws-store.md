## AWS LangGraph store for long term memory

https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ddb-langgraph-memory.html
```java
namespace = ("memories", "acme-corp", "user-8812")

store.put(namespace, "mem-1", {
    "text": "Account runs a proxy that closes idle sockets after 60 seconds",
    "source": "ticket-4471",
})
store.put(namespace, "mem-2", {
    "text": "Customer prefers email, asked not to be called by phone",
    "source": "ticket-4471",
})
store.put(namespace, "mem-3", {
    "text": "Uses a custom build of the SDK pinned to version 2.14",
    "source": "ticket-4502",
})
```

This code writes three distinct long-term memories into an Amazon DynamoDB-backed LangGraph `DynamoDBStore`, scoping them to a specific user within a tenant and automatically indexing them for semantic search.

### 1. Defining the Namespace Scope

```python
namespace = ("memories", "acme-corp", "user-8812")

```

* **Hierarchical Scoping:** The tuple defines a multi-tenant hierarchy (`category`, `tenant_id`, `user_id`), isolating these memories specifically to `user-8812` at `acme-corp`.
* **Partition Key & Search Boundary:** Under the hood, `DynamoDBStore` joins this tuple to form the DynamoDB table's partition key. Because semantic search is pinned to an exact namespace, future `store.search()` calls using this namespace will only search `user-8812`'s memories—preventing cross-tenant data leaks and keeping search costs proportional to a single user's data rather than the entire table.

### 2. Storing and Embedding Memories

```python
store.put(namespace, "mem-1", {
    "text": "Account runs a proxy that closes idle sockets after 60 seconds",
    "source": "ticket-4471",
})

```

Each `store.put()` call saves a key-value item under that namespace:

* **Arguments:** It takes the `namespace`, a unique item key (`"mem-1"`, `"mem-2"`, `"mem-3"`), and a dictionary payload.
* **Selective Vector Embedding:** Based on the store configuration shown earlier on the page (`fields=["text"]`), `DynamoDBStore` automatically passes *only* the `"text"` string to the embedding model (Amazon Titan Text Embeddings V2) and indexes the resulting vector asynchronously.
* **Bookkeeping Metadata:** The `"source"` field (e.g., `"ticket-4471"`) is stored alongside the memory for provenance/reference, without polluting the vector embedding with ticket IDs.

### How It's Used Later

Once written, an agent in a future conversation thread can query `store.search(namespace, query="connection drops after a minute")` and retrieve `"mem-1"` by semantic meaning—even though the query doesn't share exact keywords like `"proxy"` or `"sockets"`. Note that because the vector index is eventually consistent, a `search()` run immediately after `put()` may not reflect the new items right away; if the agent needs the memory within the same turn, it should fetch it directly by its key (`"mem-1"`).



