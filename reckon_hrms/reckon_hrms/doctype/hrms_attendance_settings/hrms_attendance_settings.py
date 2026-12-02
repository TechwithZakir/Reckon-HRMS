from frappe.model.document import Document


class HRMSAttendanceSettings(Document):
    def validate(self):
        if (self.overtime_alert_hours or 0) < 0 or (self.overtime_alert_hours or 0) > 24:
            from frappe import _, throw

            throw(_("Overtime alert hours must be between 0 and 24."))
