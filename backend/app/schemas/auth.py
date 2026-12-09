import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

from app.services.security import PASSWORD_MAX_BYTES


def _fits_bcrypt(password: str) -> str:
    """bcrypt's limit is in bytes, which no character count can express: forty
    accented letters are forty characters and eighty bytes. Measured here, the
    answer is a sentence; left to bcrypt, it was a 500."""
    if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise PydanticCustomError(
            "password_too_long",
            f"that password is too long: a password can be at most {PASSWORD_MAX_BYTES} bytes, and accented "
            "letters, other alphabets and emoji take 2 to 4 bytes each, so they reach it in fewer characters. "
            "Choose a shorter one.",
        )
    return password


#: A password being set. The one used to check a login is a plain `str`: a
#: password this API could never have stored simply doesn't match.
NewPassword = Annotated[
    str,
    Field(min_length=8, description=f"At least 8 characters, and at most {PASSWORD_MAX_BYTES} bytes as UTF-8."),
    AfterValidator(_fits_bcrypt),
]

#: A name somebody reads. Stripped before it is measured, so one made of nothing
#: but spaces is refused rather than stored as an empty string.
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class RegisterIn(BaseModel):
    email: EmailStr
    password: NewPassword
    display_name: Name
    # Both optional, so a client written against the pre-Q19 API still registers
    # (into a household of its own — see the endpoint docstring).
    invite_code: str | None = Field(
        default=None,
        max_length=64,
        description="A household invite code from POST /auth/invites. Omit to start a new, empty household.",
    )
    household_name: Name | None = Field(
        default=None,
        description="Names the new household. Ignored when invite_code is given. Defaults to 'Home'.",
    )


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class LogoutIn(BaseModel):
    #: Every session of this account rather than just the one presenting it.
    everywhere: bool = False


class PasswordChangeIn(BaseModel):
    # Optional since Q33, for the one account that has none: one made through
    # the identity provider sets its first password with a fresh sign-in there
    # instead. Every account with a password still has to send it.
    current_password: str | None = None
    new_password: NewPassword


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    created_at: datetime
    # Which household this account is in. Added with Q19: once a server holds
    # more than one, "did my invite land me in the right place?" is a question
    # the client has to be able to answer.
    household_id: uuid.UUID
    household_name: str | None = None
    # Q23: which member leads this household. A client compares it with `id` to
    # decide whether to offer the invite and remove controls at all, rather than
    # offering them and letting the server refuse.
    household_lead_user_id: uuid.UUID | None = None
    # Q26: true while this account has yet to confirm its address with the code
    # emailed to it, which is when inviting and URL ingest are refused. Always
    # false on a server that cannot send email, which verifies nobody.
    email_verification_pending: bool = False
    # Q33: false for an account made by signing in through the identity
    # provider, which confirms what a password would (deleting the account,
    # say) by signing in there again. A client reads it to know which to ask.
    has_password: bool = True

    @model_validator(mode="before")
    @classmethod
    def _pull_household_name(cls, data: object) -> object:
        """Flatten `user.household.name` onto the schema. Iterating
        `model_fields` rather than listing them keeps this correct as fields are
        added."""
        household = getattr(data, "household", None)
        if household is None:
            return data
        flattened = {name: getattr(data, name) for name in cls.model_fields if hasattr(data, name)}
        flattened["household_name"] = household.name
        flattened["household_lead_user_id"] = household.lead_user_id
        return flattened


class AuthOut(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserOut


class TokenCreateIn(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class TokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    label: str | None
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None


class TokenCreatedOut(TokenOut):
    token: str  # the plaintext PAT — shown exactly once


class AccountDeleteIn(BaseModel):
    # In the body, never a query parameter — a password in a URL ends up in
    # access logs and proxy caches.
    password: str | None = Field(
        default=None,
        description=(
            "Your current password, to confirm the deletion. An account with no password (one made through the "
            "identity provider) leaves it out and confirms by having signed in there in the last few minutes."
        ),
    )


class AccountDeletedOut(BaseModel):
    household_deleted: bool
    detail: str


class PasswordResetRequestIn(BaseModel):
    email: EmailStr


class PasswordResetConfirmIn(BaseModel):
    code: str = Field(min_length=1, max_length=64, description="The code from the reset email.")
    new_password: NewPassword


class EmailVerifyIn(BaseModel):
    code: str = Field(min_length=1, max_length=64, description="The code from the verification email.")


class AcceptedOut(BaseModel):
    detail: str


class InviteCreateIn(BaseModel):
    expires_in_days: int = Field(default=7, ge=1, le=90)


class InviteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    accepted_by_user_id: uuid.UUID | None


class InviteCreatedOut(InviteOut):
    code: str  # the plaintext invite code — shown exactly once


class HouseholdMemberOut(BaseModel):
    """One person in the household, as the other members see them.

    Emails are included deliberately: everyone here already shares a recipe
    library, a plan and a shopping list, so an address is not the secret in the
    room — and "which of these two accounts is my partner's" needs answering.
    """

    id: uuid.UUID
    display_name: str
    email: str
    created_at: datetime
    is_lead: bool
    # Who admitted them, from the invite they redeemed. None for the person who
    # started the household, and None once their inviter deletes their account
    # (the reference is SET NULL, decision Q20).
    invited_by_user_id: uuid.UUID | None = None


class HouseholdOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    lead_user_id: uuid.UUID | None
    members: list[HouseholdMemberOut]


class HouseholdUpdateIn(BaseModel):
    """Both fields are optional, but sending neither is a mistake worth naming
    rather than a no-op worth pretending succeeded."""

    name: Name | None = None
    lead_user_id: uuid.UUID | None = Field(
        default=None,
        description="Hand the lead to another member of this household. They must already be in it.",
    )

    @model_validator(mode="after")
    def _something_to_do(self) -> "HouseholdUpdateIn":
        if self.name is None and self.lead_user_id is None:
            raise ValueError("send a name, a lead_user_id, or both — this request changes nothing")
        return self


class MemberRemovedOut(BaseModel):
    """`you_left` is the difference between "they are gone" and "you are". When
    it is true the caller's own household has changed under them, and their
    next read of anything will be of somewhere else."""

    removed_user_id: uuid.UUID
    you_left: bool
    detail: str


class InviteRedeemIn(BaseModel):
    code: str = Field(min_length=1, max_length=64, description="The invite code, as it was given to you.")
    force: bool = Field(
        default=False,
        description=(
            "Required when you are the only member of your current household: it holds recipes and "
            "history that nobody will be able to reach once you leave, and this is you saying they may go. "
            "Send your password with it."
        ),
    )
    # Optional, so the request every client already sends is still well-formed;
    # the endpoint says when it is needed. In the body, never a query parameter,
    # for the same reason as AccountDeleteIn.
    password: str | None = Field(
        default=None,
        description=(
            "Your current password. Needed when you are the only member of your current household, since "
            "joining another one deletes it, and whenever force is true. It is the same confirmation "
            "DELETE /auth/me asks for."
        ),
    )


# ------------------------------------------------------------ OpenID Connect


class OidcAppBinding(BaseModel):
    """How a native app starts a trip (#286). A browser is bound to its trip by
    a cookie; an app can't be, since the provider's page runs in a browser the
    app doesn't share cookies with. So the app makes a secret, sends its SHA-256
    here, and shows the secret itself to `POST /auth/oidc/complete`: only the
    app that started a trip can finish it. Leave both out from a browser."""

    client: Literal["ios"] | None = Field(
        default=None,
        description='"ios" from the iPhone app: the provider sends it back to yamp://sso/<handoff> instead of the web app.',
    )
    app_verifier_hash: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Lowercase hex SHA-256 of a secret the app keeps until POST /auth/oidc/complete. Needed with client.",
    )

    @model_validator(mode="after")
    def _both_or_neither(self) -> "OidcAppBinding":
        if (self.client is None) != (self.app_verifier_hash is None):
            raise ValueError("send client and app_verifier_hash together, or neither (a browser sends neither)")
        return self


class OidcAppIn(OidcAppBinding):
    """The body `POST /auth/oidc/reauth` and `POST /auth/oidc/link` take from an app."""


class OidcStartIn(OidcAppBinding):
    """Where a sign-in through the identity provider starts (Q33). Both fields
    only matter if this turns out to be somebody's first visit, and mean what
    they mean on `POST /auth/register`."""

    invite_code: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "A household invite code. If this sign-in makes a new account, it joins that household rather than "
            "starting one of its own. Ignored for somebody who already has an account."
        ),
    )
    household_name: Name | None = Field(
        default=None, description="Names the household a new account starts. Ignored with an invite code."
    )


class OidcRedirectOut(BaseModel):
    authorization_url: str = Field(description="Send the browser here; it comes back to /auth/oidc/callback.")


class OidcCompleteIn(BaseModel):
    handoff: str = Field(min_length=1, max_length=128, description="What the callback put after #/sso/.")
    app_verifier: str | None = Field(
        default=None,
        min_length=32,
        max_length=128,
        description="The secret whose hash an app sent when it started the trip. A browser sends none.",
    )


class OidcCompleteOut(BaseModel):
    #: "signin", "link" or "reauth": what the trip was for.
    intent: str
    #: A new session for signin and reauth; none for link, which keeps the one
    #: it started with.
    token: str | None = None
    token_type: str = "bearer"
    user: UserOut
    #: Anything worth saying beside the success, as a sentence.
    detail: str | None = None


class OidcStatusOut(BaseModel):
    provider_name: str
    linked: bool
    linked_at: datetime | None = None
    has_password: bool
