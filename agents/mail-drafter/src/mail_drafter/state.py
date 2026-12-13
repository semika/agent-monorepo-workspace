from typing import Annotated, TypedDict
from langgraph.graph.message import add_messages

class AgentState(TypedDict):
    merchant_id: str
    messages: Annotated[list, add_messages]
    user_id: str
    user_query: str
    draft_response: str
    draft_calls: int
    reviewer_calls: int
    review_decision: str
    review_reason: str
    revision_count: int
    ready: bool
    pending_question: str
    clarification_rounds: int
    email_category: str