import os
import time
import re

from collections import defaultdict
from datetime import datetime, timedelta
from fastapi import FastAPI, status, Response, Header
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, select, delete, func, and_, exc
from sqlalchemy.orm import Session, aliased
from pydantic import BaseModel, Field, BeforeValidator, AfterValidator
from typing import Annotated
from enum import Enum
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError

from auth_service.models import InviteToken, User, Token, Group, Role, RoleType, ROLE_TYPE_ADMIN, ROLE_TYPE_BASIC

# Set the desired time zone
os.environ['TZ'] = 'Europe/Moscow'
time.tzset()

email_pattern = re.compile("^[\w\d_.+-]+@[\w\d_.+-]+\.[\w\d_.+-]+$")
TeamMember = aliased(User, name="team_member")

EMAIL_MIN_LENGTH = 6
PASSWORD_MIN_LENGTH = 8
SUCCESS_FLAG_NAME = 'success'
MESSAGE_NAME = 'message'
TOKEN_ACCESS_NAME = 'access_token'
TOKEN_REFRESH_NAME = 'refresh_token'

class TokenType(Enum):
  access = 'access'
  refresh = 'refresh'
  reset = 'reset'

TIMESHEETS_SERVICE_HOST = 'http://timesheets_service:80'

app = FastAPI()
app.add_middleware(
  CORSMiddleware,
  allow_origins=[
    # change to frontend server host
    'http://localhost:8081',
    'http://localhost:8082',
    'http://localhost:8083',
    TIMESHEETS_SERVICE_HOST,
  ],
  allow_credentials=True,
  allow_methods=["*"],
  allow_headers=["*"],
)

engine = create_engine(
  "postgresql+psycopg://auth:easypass@auth_db:5432/auth"
  # "postgresql+psycopg://auth:easypass@0.0.0.0:55432/auth"

)


def truncate(value: any) -> str:
  if (isinstance(value, str)):
    return value.strip()
  
  raise ValueError(f'{value} is not a string.')


def check_email(value: str) -> str:
  if (email_pattern.match(value)):
    return value

  raise ValueError(f'{value} is not a valid email.')


def no_whitespace(value: str) -> str:
  if (re.search(r"\s", value)):
    raise ValueError("Whitespace is not allowed.")
  
  return value


class SignupBody(BaseModel):
  fullname: Annotated[str, Field(min_length=3), BeforeValidator(truncate)]
  email: Annotated[str, Field(min_length=EMAIL_MIN_LENGTH), AfterValidator(no_whitespace), AfterValidator(check_email)]
  password: Annotated[str, Field(min_length=PASSWORD_MIN_LENGTH), AfterValidator(no_whitespace)]
  

class LoginBody(BaseModel):
  email: Annotated[str, Field(min_length=EMAIL_MIN_LENGTH), AfterValidator(no_whitespace), AfterValidator(check_email)]
  password: Annotated[str, Field(min_length=PASSWORD_MIN_LENGTH), AfterValidator(no_whitespace)]


def generate_token():
  return str(uuid4())


@app.post("/signup")
async def signup(response: Response, form: SignupBody):
  user_dict = form

  unique_email = False
  with Session(engine) as session:
    stmt = select(User).where(User.email == user_dict.email)
    try:
      user = session.scalars(stmt).one()
    except exc.NoResultFound:
      unique_email = True

  if not unique_email:
    response.status_code = status.HTTP_400_BAD_REQUEST
    return {
      SUCCESS_FLAG_NAME: False,
      MESSAGE_NAME: "Email is occupied. Try different one."
    }
  
  with Session(engine) as session:
    stmt = select(RoleType).where(RoleType.name == ROLE_TYPE_ADMIN)
    try:
      role_type_admin = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Cannot find admin role type."
      }

    access_token = generate_token()
    refresh_token = generate_token()
    ph = PasswordHasher()
    group = Group(name=user_dict.email)
    new_user = User(
      fullname=user_dict.fullname,
      email=user_dict.email,
      password_hash=ph.hash(user_dict.password),
      tokens=[
        Token(value=access_token, type=TokenType.access.value, expires=datetime.now() + timedelta(hours=24)),
        Token(value=refresh_token, type=TokenType.refresh.value, expires=datetime.now() + timedelta(days=7)),
      ],
      groups=[group],
      roles=[Role(type=role_type_admin, group=group, constant=True)]
    )
    session.add(new_user)
    session.commit()


  return {
    SUCCESS_FLAG_NAME: True,
    TOKEN_ACCESS_NAME: access_token,
    TOKEN_REFRESH_NAME: refresh_token,  
  }


@app.post("/login")
async def login(response: Response, form: LoginBody):
  login_dict = form

  with Session(engine) as session:
    stmt = select(User).where(User.email == login_dict.email)
    try:
      user = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_404_NOT_FOUND
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong email or password.",
      }
    try:
      ph = PasswordHasher()
      ph.verify(hash, login_dict.password)
      if ph.check_needs_rehash(hash):
        user.password_hash = ph.hash(login_dict.password)
        session.commit()

    except (VerifyMismatchError, InvalidHashError):
      response.status_code = status.HTTP_404_NOT_FOUND
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong email or password.",
      }
  
  with Session(engine) as session:
    # # удалить старые токены
    # stmt = delete(Token).where(Token.user_id == user.id, Token.type.in_([TokenType.access.value, TokenType.refresh.value]))
    # session.execute(stmt)
    # session.commit()

    # создать новые токены и отправить на фронт
    access_token = generate_token()
    refresh_token = generate_token()
    token_list = [
      Token(user_id=user.id, value=access_token, type=TokenType.access.value, expires=datetime.now() + timedelta(hours=24)),
      Token(user_id=user.id, value=refresh_token, type=TokenType.refresh.value, expires=datetime.now() + timedelta(days=7)),
    ]
    session.add_all(token_list)
    session.commit()

  return {
    SUCCESS_FLAG_NAME: True,
    TOKEN_ACCESS_NAME: access_token,
    TOKEN_REFRESH_NAME: refresh_token,  
  }


@app.post("/logout")
async def logout(response: Response,
                 access_token: Annotated[str | None, Header()] = None,
                 refresh_token: Annotated[str | None, Header()] = None):
  with Session(engine) as session:
    access_token_stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token)
    try:
      access_token_obj = session.scalars(access_token_stmt).one()
      if access_token_obj:  
        session.delete(access_token_obj)
        session.commit()
    except exc.NoResultFound:
      response.status_code = status.HTTP_404_NOT_FOUND
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong access token.",
      }
      
    refresh_token_stmt = select(Token).where(Token.type == TokenType.refresh.value, Token.value == refresh_token)
    try:
      refresh_token_obj = session.scalars(refresh_token_stmt).one()
      if refresh_token_obj:  
        session.delete(refresh_token_obj)
        session.commit()
    except exc.NoResultFound:
      pass

  return {
    SUCCESS_FLAG_NAME: True,
  }


def get_access_token(access_token: str) -> Token | None:
  token = None
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      pass

  return token

@app.get("/verify")
async def verify(response: Response, access_token: Annotated[str | None, Header()] = None):
  token = None
  if access_token:
    token = get_access_token(access_token)
  if not token:
    response.status_code = status.HTTP_403_FORBIDDEN
    return {
      SUCCESS_FLAG_NAME: False,
      MESSAGE_NAME: "Wrong access token or access token expired",
    }

  return {
    SUCCESS_FLAG_NAME: True,
  }


@app.post("/refresh")
async def refresh(refresh_token: str, response: Response):
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.refresh.value, Token.value == refresh_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong refresh token or refresh token expired",
      }

  if token:
    with Session(engine) as session:
      # удалить старые токены
      stmt = delete(Token).where(Token.user_id == token.user_id, Token.type.in_([TokenType.access.value, TokenType.refresh.value]))
      session.execute(stmt)
      session.commit()

      # создать новые токены и отправить на фронт
      access_token = generate_token()
      refresh_token = generate_token()
      token_list = [
        Token(user_id=token.user_id, value=access_token, type=TokenType.access.value, expires=datetime.now() + timedelta(hours=24)),
        Token(user_id=token.user_id, value=refresh_token, type=TokenType.refresh.value, expires=datetime.now() + timedelta(days=7)),
      ]
      session.add_all(token_list)
      session.commit()

    return {
      SUCCESS_FLAG_NAME: True,
      TOKEN_ACCESS_NAME: access_token,
      TOKEN_REFRESH_NAME: refresh_token, 
    }
    
  response.status_code = status.HTTP_403_FORBIDDEN
  return {
    SUCCESS_FLAG_NAME: False,
    MESSAGE_NAME: "Something went wrong.",
  }


@app.get("/self")
async def get_self(response: Response, access_token: Annotated[str | None, Header()] = None):
  token = None
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong access token or access token expired.",
      }

    user = token.user
    mapped_user = {
      'id': user.id,
      'email': user.email,
      'fullname': user.fullname,
      'roles': [{
        'group': r.group.name,
        'roleType': r.type.name,
      } for r in user.roles]
    }

  return {
    SUCCESS_FLAG_NAME: True,
    "data": mapped_user,
  }


@app.get("/groups")
async def get_groups(response: Response, access_token: Annotated[str | None, Header()] = None):
  token = None
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong access token or access token expired.",
      }

    user = token.user
    # step 1: retrieve groups ids of the groups that the user belongs to
    stmt = (
      select(
        Role.user_id,
        Group.name.label("group_name"),
        Group.id.label("group_id"),
      )
      .outerjoin(Group, Role.group_id == Group.id)
      .where(Role.user_id == user.id,)
    )
    roles_and_groups = session.execute(stmt).all()

    # step2: retrieve users, along with their roles and the groups they belong to, who are members of the same groups
    stmt = (
      select(
        Role.user_id,
        User.email,
        RoleType.name.label("role_name"),
        Group.name.label("group_name"),
        Role.constant,
      )
      .outerjoin(RoleType, Role.type_id == RoleType.id)
      .outerjoin(Group, Role.group_id == Group.id)
      .outerjoin(User, Role.user_id == User.id)
      .where(Group.id.in_([row['group_id'] for row in roles_and_groups]))
    )
    teams = session.execute(stmt).all()

    # step 3: create a dict with groups as keys and dicts of user info as values
    groups = defaultdict(list)
    for row in teams:
      groups[row["group_name"]].append({
        "email": row["email"],
        "group": row["group_name"],
        "role": row["role_name"],
        "constantRole": row["constant"]
      })

  return {
    SUCCESS_FLAG_NAME: True,
    "data": dict(groups),
  }

class InviteBody(BaseModel):
  group_name: Annotated[str, Field(min_length=1), BeforeValidator(truncate)]

@app.post("/invite-token")
async def generate_invite_token(form: InviteBody, response: Response, access_token: Annotated[str | None, Header()] = None):
  token = None
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong access token or access token expired.",
      }

    # retrieve role with type Admin and group that matches requested one and user that matches one from access token
    stmt = (
      select(
        Role.user_id,
        User.email,
        RoleType.name.label("role_name"),
        Group.name.label("group_name"),
        Group.id.label("group_id"),
        Role.constant,
      )
      .outerjoin(RoleType, Role.type_id == RoleType.id)
      .outerjoin(Group, Role.group_id == Group.id)
      .outerjoin(User, Role.user_id == User.id)
      .where(and_(
        User.id == token.user.id,
        Group.name == form.group_name,
        RoleType == ROLE_TYPE_ADMIN,
      ))
    )
    try:
      result = session.execute(stmt).one()
    except exc.MultipleResultsFound:
      response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Multiple admin roles for the same group found",
      }
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "No admin role found for the requested group",
      }
    group_id = result["group_id"]
    invite_token = InviteToken(user=token.user, group_id=group_id, value=generate_token(), expires=datetime.now() + timedelta(days=2))
    session.commit()

  return {
    SUCCESS_FLAG_NAME: True,
    "data": invite_token.value,
  }

@app.get("invite-tokens")
async def get_invite_tokens(response: Response, access_token: Annotated[str | None, Header()] = None):
  token = None
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong access token or access token expired.",
      }

    stmt = (
      select(
        Group.name.label("group_name"),
        Group.id.label("group_id"),
        InviteToken.value
      )
      .join(Group, Group.id == InviteToken.group_id)
      .where(and_(
        InviteToken.user_id == token.user.id,
        InviteToken.expires >= datetime.now(),
      ))
    )
    results = session.execute(stmt).all()
    
    return {
      SUCCESS_FLAG_NAME: True,
      "data": [{
        "group_name": it["group_name"],
        "group_id": it["group_id"],
        "value": it["value"],
      } for it in results]
    }


class InviteTokenBody(BaseModel):
  token: Annotated[str, Field(min_length=1), BeforeValidator(truncate)]


@app.post("invite-submit")
async def post_invite_submit(form: InviteTokenBody, response: Response, access_token: Annotated[str | None, Header()] = None):
  token = None
  with Session(engine) as session:
    stmt = select(Token).where(Token.type == TokenType.access.value, Token.value == access_token, Token.expires >= datetime.now())
    try:
      token = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_403_FORBIDDEN
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Wrong access token or access token expired.",
      }

    stmt = (
      select(
        Group.name.label("group_name"),
        Group.id.label("group_id"),
        InviteToken.value
      )
      .join(Group, Group.id == InviteToken.group_id)
      .where(and_(
        InviteToken.value == form.token,
        InviteToken.expires >= datetime.now(),
      ))
    )
    results = session.execute(stmt).all()
    if (len(results) == 0):
      response.status_code = status.HTTP_404_NOT_FOUND
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "No requested tokens found"
      }
    
    role_type=None
    stmt = select(RoleType).where(RoleType.name == ROLE_TYPE_BASIC)
    try:
      role_type = session.scalars(stmt).one()
    except exc.NoResultFound:
      response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
      return {
        SUCCESS_FLAG_NAME: False,
        MESSAGE_NAME: "Cannot find basic role type",
      }

    role = Role(
      user = token.user,
      group_id=results[0]["group_id"],
      type=role_type,
      constant=False,
    )
    session.add(role)
    session.commit()

  return {
    SUCCESS_FLAG_NAME: True
  }
  
