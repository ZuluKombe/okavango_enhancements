from okavango_enhancements.imr.reports import execute as run


def execute(filters=None):
    return run('Pending Approval Register', filters)
