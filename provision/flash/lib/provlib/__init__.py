"""provlib: flasher-side library for the Clip Total 3 (Kozen K1352, MT6768) provisioning pipeline.

Everything here runs on the lab box. Only session.py talks to the device, and only through the
mtkp command it is given (the real patched mtkclient, or the fake in flash/tests for offline tests).
"""
