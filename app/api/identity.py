"""Identity API"""
from fastapi import APIRouter

from app.core.resonance import identity_block, sign_short
from app.core import memory

router = APIRouter(tags=["identity"])


@router.get("/api/identity")
async def identity():
    block = identity_block()
    block["memory"] = memory.stats()
    block["sample_digest"] = sign_short("АКСИ online")
    block["digest_scope"] = "integrity label only; not a digital signature or proof of authorship"
    return block
