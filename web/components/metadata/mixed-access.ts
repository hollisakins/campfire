/** Whether public or restricted tells these programs apart: otherwise it is neither shown nor offered as a filter. */
export function mixedAccess(programs: { is_public: boolean }[]): boolean {
  return programs.some((p) => p.is_public) && programs.some((p) => !p.is_public);
}
