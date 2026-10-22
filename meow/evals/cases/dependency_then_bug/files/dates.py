from dateutil.relativedelta import relativedelta


def add_months(d, months):
    return d + relativedelta(months=months)


def age_in_years(born, today):
    return (today - born).days // 365
