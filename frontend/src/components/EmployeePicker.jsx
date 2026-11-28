import { Field, useLoad } from './ui.jsx'

export function useEmployees(api) {
  return useLoad(() => api.get('/employees?limit=200'))
}

export default function EmployeePicker({ employees, value, onChange }) {
  return (
    <Field label="Employee">
      <select value={value ?? ''} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}>
        <option value="">Select…</option>
        {(employees || []).map((e) => (
          <option key={e.id} value={e.id}>{e.employee_number} – {e.first_name} {e.last_name}</option>
        ))}
      </select>
    </Field>
  )
}
