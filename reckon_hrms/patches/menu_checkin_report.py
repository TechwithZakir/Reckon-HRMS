"""Re-apply the menu so the Check-in and Attendance report and Attendance Settings sit under Time & Attendance."""

from reckon_hrms.patches.desk_menu_arrangement import execute as arrange_menu


def execute():
    arrange_menu()
