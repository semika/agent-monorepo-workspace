from langchain_aws import BedrockEmbeddings
from langgraph_checkpoint_aws import DynamoDBStore

class DynamoDBAWSStore():

    def __init__(self, table_name: str, aws_region: str, embedding_model_id: str, dims: int = 1536):
        self.table_name = table_name
        self.aws_region = aws_region

        #Initialize the store
        self.store = DynamoDBStore(
            table_name = self.table_name,
            region_name = self.aws_region,
            index = {
                "embed": BedrockEmbeddings(model_id=embedding_model_id, region_name='us-east-1'),
                "dims": dims,
                "fields": ["content", "email_category"],
                "distance_function": "COSINE",
            },
        )

        self.store.setup()
