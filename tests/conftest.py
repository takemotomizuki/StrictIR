"""Shared fixtures. The chapter-8 sample is the project's acceptance case."""

from __future__ import annotations

import os
import sys

import pytest

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
if SRC not in sys.path:
    sys.path.insert(0, os.path.abspath(SRC))

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# The requirements document's chapter-8 stream, verbatim. It must compile
# unchanged; that is the contract the whole toolchain is measured against.
CH8_SOURCE = (
    "@db User{id:ID!,status:Enum[ACTIVE,SUSPENDED]!};"
    "@invariant User.status==DELETED=>Session.count==0;"
    "@matrix AuthMatrix{[CUSTOMER,ACTIVE]=>ALLOW,[CUSTOMER,SUSPENDED]=>DENY(ERR_SUSPENDED)};"
    "@fn Login(u:User)->Res@pre{u.status!=SUSPENDED}"
    "{?u.status==ACTIVE#T[ACTIVE=>ALLOW]->ALLOW;?_#T[=>DENY]->DENY}"
)


@pytest.fixture
def ch8() -> str:
    return CH8_SOURCE


@pytest.fixture(scope="session")
def repo_root() -> str:
    return REPO_ROOT
