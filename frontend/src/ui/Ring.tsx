/** A small ring that turns while something runs. `still`: it hasn't been done. */
export const Ring = ({ still }: { still?: boolean }) => <span className={`ring ${still ? 'still' : ''}`} aria-hidden />
