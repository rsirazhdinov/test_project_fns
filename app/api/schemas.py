from pydantic import BaseModel, Field, field_validator

ALLOWED_PERMISSIONS = {
    "PAYMENT_INFORMATION",
    "TAX_PAYMENT",
    "INCOME_LIST",
    "INCOME_SUMMARY",
    "CANCEL_INCOME",
    "CANCEL_ANY_INCOME",
    "TAXPAYER_UPDATE",
    "PERMISSIONS_MGMT",
    "INCOME_REGISTRATION",
}


class BindRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    phone: str = Field(pattern=r"^\+?\d{10,15}$")
    inn: str | None = Field(default=None, pattern=r"^\d{10,12}$")
    permissions: list[str] = Field(min_length=1)

    @field_validator("permissions")
    @classmethod
    def check_permissions(cls, value: list[str]) -> list[str]:
        unknown = set(value) - ALLOWED_PERMISSIONS
        if unknown:
            raise ValueError(f"неизвестные права: {sorted(unknown)}")
        return value


class BindResponse(BaseModel):
    user_id: int
    status: str


class UserOut(BaseModel):
    id: int
    full_name: str
    phone: str
    inn: str | None
    status: str
    permissions: list[str]
    confirmed_permissions: list[str] | None
    application_id: str | None
    error_text: str | None
