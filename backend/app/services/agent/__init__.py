"""Services that exist because an assistant calls the API: who is calling, how often, what it may
repeat safely, what it changed, and the writes that carry an agent's safety rules.

Everything the assistant reads or writes that a person can also do in the dashboard goes through the
same services as the dashboard; this package only adds the rails around them.
"""
