"""Drawing a character's voice in the visitor's own Bailian account.

The site keeps a library per character: recorded clips and written lines to try a voice with. The visitor's own key
clones one clip at a time in the visitor's own account; every clip gives a slightly different voice, and the visitor
keeps the one they like. Alibaba bills speech to that account. The site holds no money and stores no voice.

The production API verifies the pinned library and checks each clip again before sending it.
This package is part of the public image and must not import ``voice_pay`` or ``voice_v1``.
"""
