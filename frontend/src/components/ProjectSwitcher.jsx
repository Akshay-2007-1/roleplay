export function ProjectSwitcher({ projects, active, onSwitch, disabled }) {
  return (
    <div className="project-switch">
      <select
        className="project-select"
        value={active || ''}
        disabled={disabled}
        onChange={e => onSwitch(e.target.value)}
        aria-label="Active project"
      >
        {(projects || []).map(p => <option key={p} value={p}>{p}</option>)}
      </select>
    </div>
  );
}
