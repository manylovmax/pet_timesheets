from datetime import datetime
from sqlalchemy import ForeignKey, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from typing import List


class OrmBase(DeclarativeBase):
  pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
      server_default=func.now(),  # Database generates the time on insert
      nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
      server_default=func.now(),  # Database generates initial time
      onupdate=func.now(),        # SQLAlchemy refreshes it automatically on updates
      nullable=False
    )


class User(TimestampMixin, OrmBase):
  __tablename__ = 'user'
  id: Mapped[int] = mapped_column(primary_key=True)
  fullname: Mapped[str]
  email: Mapped[str]
  password_hash: Mapped[str]

  tokens: Mapped[List["Token"]] = relationship(back_populates="user", cascade="all")
  roles: Mapped[List["Role"]] = relationship(back_populates="user", cascade="all")
  
  own_groups = Mapped[List["Group"]] = relationship()

  def __repr__(self) -> str:
    return f"User(id={self.id!r}, fullname={self.fullname!r}, email={self.email!r})"


class Token(TimestampMixin, OrmBase):
  __tablename__ = 'token'
  id: Mapped[int] = mapped_column(primary_key=True)

  user_id: Mapped[int] = mapped_column(ForeignKey('user.id'))
  user: Mapped["User"] = relationship(back_populates="tokens")

  type: Mapped[str]
  value: Mapped[str]
  expires: Mapped[datetime]

  def __repr__(self) -> str:
    return f"Token(id={self.id!r}, type={self.type!r}, value={self.value!r}, expires={self.expires!r})"


class Group(TimestampMixin, OrmBase):
  __tablename__ = 'group'
  id: Mapped[int] = mapped_column(primary_key=True)
  owner_id: Mapped[int] = mapped_column(ForeignKey('user.id'))
  name: Mapped[str]

  roles: Mapped[List["Role"]] = relationship(back_populates="group")

  def __repr__(self) -> str:
    return f"Group(id={self.id!r}, owner_id={self.owner_id!r}, name={self.name!r})"


ROLE_TYPE_ADMIN = "ADMIN"
ROLE_TYPE_BASIC = "BASIC"


class RoleType(TimestampMixin, OrmBase):
  __tablename__ = 'role_type'
  id: Mapped[int] = mapped_column(primary_key=True)
  name: Mapped[str]

  roles: Mapped[List["Role"]] = relationship(back_populates="type")

  def __repr__(self) -> str:
    return f"RoleType(id={self.id!r}, name={self.name!r})"


class Role(TimestampMixin, OrmBase):
  __tablename__ = 'role'
  id: Mapped[int] = mapped_column(primary_key=True)

  user_id: Mapped[int] = mapped_column(ForeignKey('user.id'))
  user: Mapped["User"] = relationship(back_populates="roles")

  type_id: Mapped[int] = mapped_column(ForeignKey('role_type.id'))
  type: Mapped["RoleType"]= relationship(back_populates="roles")

  group_id: Mapped[int] = mapped_column(ForeignKey('group.id'))
  group: Mapped["Group"] = relationship(back_populates="roles")

  constant: Mapped[bool]
  
  def __repr__(self) -> str:
    return f"Role(id={self.id!r}, user_id={self.user_id!r}, type={self.type.title!r}, constant={self.constant!r})"


class InviteToken(TimestampMixin, OrmBase):
  __tablename__ = 'invite_token'
  id: Mapped[int] = mapped_column(primary_key=True)

  user_id: Mapped[int] = mapped_column(ForeignKey('user.id'))
  user: Mapped["User"] = relationship()

  group_id: Mapped[int] = mapped_column(ForeignKey('group.id'))
  group: Mapped["Group"] = relationship()

  value: Mapped[str]
  expires: Mapped[datetime]

  def __repr__(self) -> str:
    return f"InviteToken(id={self.id!r}, user_id={self.user_id!r}, group_id={self.group_id!r}, value={self.value!r})"

  