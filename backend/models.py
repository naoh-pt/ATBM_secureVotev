from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .media import PORTRAIT_MAX_CHARS


Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
OptionalShort = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
OptionalLong = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Encoded = Annotated[str, StringConstraints(min_length=1, max_length=700)]
Token = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, max_length=254)]
Password = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Portrait = Annotated[str, StringConstraints(max_length=PORTRAIT_MAX_CHARS)]
CitizenId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=12, pattern=r"^[0-9]{12}$")]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)]
BirthDate = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PasswordProof(Payload):
    email: Email
    password: Password


class VoterFields(Payload):
    phone: Phone | None = None
    birth_date: BirthDate | None = None
    affiliation: OptionalShort | None = None


class Registration(PasswordProof, VoterFields):
    full_name: Short
    citizen_id: CitizenId
    identity_photo: Portrait
    portrait: Portrait | None = None


class Challenge(PasswordProof):
    device_public_key: Encoded | None = None
    device_name: Short | None = None
    enrollment_code: Token | None = None


class ChallengeProof(Payload):
    challenge_id: Token
    signature: Encoded


class ReturningDevice(Payload):
    email: Email
    device_grant: Token
    password: Password | None = None


class Refresh(Payload):
    refresh_token: Token


class Profile(VoterFields):
    full_name: Short | None = None
    portrait: Portrait | None = None


class PasswordUpdate(Payload):
    current_password: Password
    new_password: Password


class Candidate(Payload):
    id: Identifier | None = None
    position_id: Identifier | None = None
    voter_id: Identifier | None = None
    use_voter_portrait: bool = False
    name: Short
    affiliation: OptionalShort = ""
    description: OptionalLong = ""
    initials: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8)] | None = None
    portrait: Portrait | None = None
    experience: OptionalLong | None = None
    platform: OptionalLong | None = None
    contact_email: Email | None = None
    contact_phone: Phone | None = None


class BallotPosition(Payload):
    id: Identifier
    title: Short


class BallotStyle(Payload):
    mode: Literal["single", "committee", "positions", "poll", "confidence", "ranked"] = "single"
    seats: int = Field(default=1, ge=1, le=20, strict=True)
    positions: list[BallotPosition] = Field(default_factory=list, max_length=20)


class Election(Payload):
    id: Identifier | None = None
    title: Short
    description: Long
    opens_at: str
    closes_at: str
    candidates: list[Candidate]
    ballot: BallotStyle | None = None


class ElectionCreation(Election):
    eligible_voter_ids: list[Identifier] = Field(default_factory=list)


class Eligibility(Payload):
    email: Email
    eligibility: Literal["pending", "approved", "ineligible"]
    reason: Long


class Ballot(Payload):
    wrapped_key: Encoded
    iv: Encoded
    ciphertext: Annotated[str, StringConstraints(min_length=1, max_length=2070)]
    authorization: ChallengeProof | None = None


class SupportRequest(PasswordProof):
    election_id: Identifier | None = None
    category: Literal["eligibility", "device", "accessibility", "ballot", "other"]
    message: Long


class SupportUpdate(Payload):
    status: Literal["open", "in_review", "resolved"]
    resolution: Long


class Recovery(Payload):
    reason: Long


class DeviceRecovery(Recovery):
    identity_verified: Literal[True]


class OperatorReissue(DeviceRecovery):
    email: Email
