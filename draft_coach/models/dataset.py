from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field

DatasetSource = Literal["synthetic_demo", "opendota"]


class Dataset(BaseModel):
    source: DatasetSource
    period_start: AwareDatetime
    period_end: AwareDatetime
    unique_match_count: Annotated[int, Field(gt=0)]
    imported_at: AwareDatetime
    demo: bool
