// Check-in and Attendance: an employee sees only their own days; HR and company admins see everyone in the company.
frappe.query_reports["Check-in and Attendance"] = {
	filters: [
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.month_start(), reqd: 1 },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", hidden: 1 },
		{ fieldname: "department", label: __("Department"), fieldtype: "Link", options: "Department", hidden: 1 },
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee", hidden: 1 },
		{ fieldname: "include_days_without_checkin", label: __("Include days without check-in"), fieldtype: "Check", default: 0 },
	],
	onload(report) {
		frappe
			.call({ method: "reckon_hrms.reckon_hrms.report.check_in_and_attendance.check_in_and_attendance.report_context" })
			.then((r) => {
				if (!(r.message && r.message.admin)) return;
				["department", "employee"].forEach((name) => {
					const filter = report.get_filter(name);
					if (filter) filter.toggle(true);
				});
				// Vendor staff without a tenant company choose the company; a tenant admin's list is already their own.
				if (!frappe.boot.reckon_tenant_company) {
					const company = report.get_filter("company");
					if (company) company.toggle(true);
				}
			});
	},
	formatter(value, row, column, data, default_formatter) {
		// Hours are shown as H:MM (1:24 is one hour 24 minutes); the cell keeps decimal hours for sorting and export.
		if (column.fieldname === "working_hours" && data && data.working_time) {
			return `<div style="text-align: right">${frappe.utils.escape_html(data.working_time)}</div>`;
		}
		value = default_formatter(value, row, column, data);
		if (!data) return value;
		if ((column.fieldname === "late_minutes" && data.late_minutes) || (column.fieldname === "early_minutes" && data.early_minutes)) {
			return `<span style="color: var(--orange-600, #c2410c); font-weight: 600">${value}</span>`;
		}
		if (column.fieldname === "status" && data.status === __("No check-in")) {
			return `<span style="color: var(--red-600, #dc2626)">${value}</span>`;
		}
		return value;
	},
};
