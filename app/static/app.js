// The only script in rekskemma. A control marked data-submit-on-change submits
// its form when it changes. With scripts off, the form's own button does the same.
document.addEventListener("change", function (event) {
  var control = event.target;
  if (control && control.form && control.hasAttribute("data-submit-on-change")) {
    control.form.submit();
  }
});
