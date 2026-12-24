# Nobody who tunes the tools may open, decode or print this file, person or agent. These are the held-out
# queries of bench_corpora.py. They show whether a gain on `dev` is general, and only while the one who
# tunes has never seen them (AGENTS.md rule 6). One that was seen is burnt: whoever keeps this file, and
# does no tuning, replaces it. Do not repeat a query in a commit message, a report or another file.
#
# They are packed so that a grep over this directory does not show them. To change one, run in this directory
#   python3 -B -c "import held_out as h; q = h.queries(); q['KEY'] = 'NEW'; print(h.pack(q))"
# and paste the output into PACKED. A key is the first argument of ask() in bench_corpora.py, which for the jq
# workloads is their name. A value has the shape of the one for `dev`: a string, or a list of arguments.
from base64 import b64decode, b64encode
import json
import zlib

PACKED = """
eNp1Vdtu4zYQ/ZWp4AZSdLGdywK5OIu2u9vmJQW6b5XUQKFoh2uJUkkqiRPn3ztDWrbcJIBhkXM9c4ZDvnhMP3jnkHqj6ScvAvxM3Mf9n3g5fhVf8Kd4
LirDFRp74ywb+2XD1nUhA1wnh1mW+Ivn9b2pqyCFLDP5GF5AhiG8wtebL7hulZAGJLxS4EpgpKIahmRFxWVZqPHWdnTkjI1+iB/vueJkNzqFyxmcTSYT
ODiA0RQuIfNk5u28jqOt5yaNtgUqbjolQXZV1Rp1QfoFN3+qa6m5Mt86yYxopK23IFSysHvMWVUP9ZpVhVysK3HHsizEn9fzQhbalOfnaRE/3+bhZfpL
/Dcu8/CKbPiT4VJvI5FoXsZbz3QSn+XIHmvbkYVUNXckP7yW8+YwMSUJbWVIltKGdP8niDUdqpd8ZeuMv41J+AIsHZ3kgw7MGwX+EoQEFoCYg8/SZQ5X
cBZs4i0jsKJNUInAjU7Mk7GkLHR357LTyh+nnw9yKjmfjSPsAf6Q+OPgogc3pe2mD80i1qYw2vmXMAMMoY3yR0cRoOF0gn4yLRHuhYU2OoGrGZxOJgHw
ofgUfpphpjjzArhDBYQzGJ1ulJ+wmBqFgf3HJCjZK76k4mVfbhnZlJHNENlwkfO0oB3CGE/lwtw74JLSOQEiD1zavhIso1dNA4jhKIAZYU0Wz4R2+WYW
kG4JY7j5qyepaSnNr19/v77pEQusYop56NAf46Gf4DoMA5ot1IgLYPhB4eO9qDj4kuiZ9moJP8MRfIZjOCToMIVzm/EI3SwaQ/UwVwYj8sizBitbUny0
ed2hrSP0sFjnglelO22K9kldCEmLB67orOtElj/0Zpok14bvWSNNAqWJbEr+kZfmFWcmblXzA7/Om3lbhZ+0nKsvvMVLg0smuKbSabgDWMOLKM8huRXY
YrxiuMZNKbRJaPMbTUsE5I7yd+KsAUdJB68fIRNoaIRZxayp22IPW+KmlRuzSt7aO4U1T9yIWf+dpW6UnWN3YcXfyWgQ+D0wq0Iu98jd0OMnToPVyMYE
UMgSEtVpc7uJMqQrIRkeEDvF+N0ztEhVYfhe3pK3ethS2qc5xurb07R0fRYuvixqvhef//tB2IYNCHChjUBn15Q0f49gcrI3veFDv54uCyvzsszvRQHQ
xp6ITmILkKfv4pkHmfd+W6pOtXFdtC663rUFZb4tHTO44adyi7J8vzqxkI3iMSu0fcueavscPDaKGohzYnC53D4ssWw2D5h9KPBVcfdtOFjiy+EW5CUk
1mdfiO4Oz3hHskZWK4Ru2L2QCxsHzfHNScI4D4kGvGbTfwKKFJB9JxWOqxJsO7I2TGzs2G+PolGcO25WdSXkctOwP6zt9c7DFliVoz0fs2p5jKzZazUd
xo4tcadv05Td0GG5sz3emb3+B9v8kSY=
"""


def queries():
    return json.loads(zlib.decompress(b64decode(PACKED)))


def pack(q):
    return b64encode(zlib.compress(json.dumps(q).encode(), 9)).decode()
