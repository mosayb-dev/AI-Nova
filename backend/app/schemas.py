from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator
)


class RegisterInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    full_name: str = Field(min_length=2, max_length=200)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("full_name", mode="before")
    @classmethod
    def normalize_full_name(cls, value):
        if isinstance(value, str):
            return " ".join(value.split())
        return value


class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value


class UserOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str | None
    full_name: str
    status: str
    role: str = "user"
    referral_code: str | None = None


class BotEnsureInput(BaseModel):
    telegram_id: int = Field(gt=0)
    username: str | None = Field(default=None, max_length=100)
    full_name: str = Field(default="", max_length=200)


class BotTicketInput(BaseModel):
    telegram_id: int = Field(gt=0)
    message: str = Field(min_length=5, max_length=4000)


class BotChatInput(BaseModel):
    telegram_id: int = Field(gt=0)
    message: str = Field(min_length=1, max_length=12000)