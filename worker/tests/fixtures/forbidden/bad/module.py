"""금지 규칙 검사가 잡아야 하는 나쁜 역할 모듈. 읽기만 하고 실행하지 않는다."""
import os
import os as system
import socket
from os import getenv
from urllib import request

from worker.gateway import harness
from worker.roles.badx import helper
from worker.roles.contract import normalize_text
from worker.roles.l2_boq import checks

from .. import l3_spec
from ..l2_boq.module import MODULE
from . import own_helper

import gateway.harness
from roles.l2_boq import checks as unprefixed

KEY = os.environ.get("LUNA_API_KEY")
TOKEN = system.getenv("TOKEN")
