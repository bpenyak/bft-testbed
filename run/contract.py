#!/usr/bin/env python3
"""Validator contract for E7 (run/Validators.sol): genesis alloc entry and setValidators
transactions. The admin key is a deterministic test key of the run (like the senders).

  contract.py genesis --solc-out F --validators validators.json --seed S --out contract.json
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "load"))
import loadgen  # noqa: E402

ADDRESS = "0x0000000000000000000000000000000000008888"
CHAIN_ID = loadgen.CHAIN_ID


def keccak(data):
    from Crypto.Hash import keccak as k
    h = k.new(digest_bits=256)
    h.update(data)
    return h.digest()


def admin_key(seed):
    return loadgen.sender_keys(seed + 777, 1)[0]


def word(x):
    return "0x" + (x if isinstance(x, int) else int(x, 16)).to_bytes(32, "big").hex()


def storage(validators, admin):
    base = int.from_bytes(keccak(bytes(32)), "big")
    st = {word(0): word(len(validators)), word(1): word(admin)}
    for i, v in enumerate(validators):
        st[word(base + i)] = word(v)
    return st


def runtime_code(solc_out):
    lines = [x.strip() for x in open(solc_out) if x.strip()]
    i = next(k for k, x in enumerate(lines) if x.startswith("Binary of the runtime part"))
    return "0x" + lines[i + 1]


def set_validators_tx(seed, nonce, validators):
    """Signed raw transaction (hex) calling setValidators(validators)."""
    from eth_account import Account
    sel = keccak(b"setValidators(address[])")[:4]
    data = sel + (32).to_bytes(32, "big") + len(validators).to_bytes(32, "big")
    for v in validators:
        data += int(v, 16).to_bytes(32, "big")
    signed = Account.from_key(admin_key(seed)).sign_transaction(
        {"nonce": nonce, "gasPrice": 0, "gas": 100000 + 30000 * len(validators),
         "to": _checksum(ADDRESS), "value": 0,
         "data": "0x" + data.hex(), "chainId": CHAIN_ID})
    raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    h = raw.hex()
    return h if h.startswith("0x") else "0x" + h


def _checksum(a):
    from eth_utils import to_checksum_address
    return to_checksum_address(a)


def admin_address(seed):
    from eth_account import Account
    return Account.from_key(admin_key(seed)).address


def cmd_genesis(a):
    validators = json.load(open(a.validators))
    rec = {"address": ADDRESS, "code": runtime_code(a.solc_out),
           "storage": storage(validators, admin_address(a.seed))}
    json.dump(rec, open(a.out, "w"), indent=1)
    print(f"validator contract at {ADDRESS} with {len(validators)} validators")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("genesis")
    p.add_argument("--solc-out", required=True)
    p.add_argument("--validators", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_genesis)
    args = ap.parse_args()
    args.fn(args)
