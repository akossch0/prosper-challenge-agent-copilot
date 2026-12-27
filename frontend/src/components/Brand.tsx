import logo from '../assets/prosper-logo.svg'

/** Prosper's logo alone (its own SVG from getprosper.ai, bundled, not hotlinked), vertically centred. Starts every app bar. */
export function Brand() {
  return (
    <span className="brand">
      <img className="brand-logo" src={logo} alt="Prosper" width={76} height={24} />
    </span>
  )
}
