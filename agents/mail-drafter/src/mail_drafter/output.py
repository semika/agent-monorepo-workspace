from pydantic import BaseModel, Field

class ClarifierDecision(BaseModel):
    ready: bool = Field(description="True if the conversation already contains every concrete detail needed to produce final content with no placeholders. False if anything is missing.")
    question: str = Field(default="", description="If ready is false, a single clear question asking for the missing detail(s). Empty string if ready is true.")

class ReviewDecision(BaseModel):
    decision: str = Field(description="Either 'approve' or 'revise'")
    reason: str = Field(description="The reason for the decision")

class DraftOutput(BaseModel):
    content: str = Field(default="", description="If final draft response is ready, put the full draft response here")  
    email_category: str = Field(description="Categorize the draft response to either 'persoanl' or 'official'")  
