"""Command line for the daily sales sheet."""
from shop.reports import collect as picker
from shop.reports.request import write_request


def confirm(day):
    return input(f"Ask for the {day} sheet? [y/N] ").lower() == "y"


def main(argv):
    command, day = argv
    if command == "fetch":
        return picker.collect(day)
    if confirm(day):
        write_request(day)
    return None
