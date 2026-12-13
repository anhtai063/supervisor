export function formValues(form) {
  return Object.fromEntries(new FormData(form));
}
