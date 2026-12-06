/// Display rules for money, used by every screen.
///
/// Capital figures (return, capital used, cash, equity, charges) are whole rupees: the numbers are
/// large and the paise only add noise. Prices keep two decimals, because a tick is often 0.05 and
/// an average cost carries four. Percentages keep two, because a return of 0.29% matters.
///
/// Values arrive from the API as decimal strings and are never used for arithmetic in the UI, so
/// parsing here is for display only.
library;

String _grouped(String digits) {
  if (digits.length <= 3) return digits;
  final last3 = digits.substring(digits.length - 3);
  var rest = digits.substring(0, digits.length - 3);
  final parts = <String>[];
  while (rest.length > 2) {
    parts.insert(0, rest.substring(rest.length - 2));
    rest = rest.substring(0, rest.length - 2);
  }
  if (rest.isNotEmpty) parts.insert(0, rest);
  return '${parts.join(',')},$last3';
}

double? _num(Object? value) {
  if (value == null) return null;
  if (value is num) return value.toDouble();
  return double.tryParse(value.toString());
}

/// Whole rupees with Indian grouping: `₹4,99,714`, `-₹132`, `—` when absent.
String inr(Object? value) {
  final d = _num(value);
  if (d == null) return '—';
  final neg = d < 0;
  return '${neg ? '-' : ''}₹${_grouped(d.abs().round().toString())}';
}

/// Whole rupees with an explicit sign for gains and losses: `+₹1,234`, `-₹286`.
String signedInr(Object? value) {
  final d = _num(value);
  if (d == null) return '—';
  if (d == 0) return '₹0';
  return '${d > 0 ? '+' : '-'}₹${_grouped(d.abs().round().toString())}';
}

/// Two decimals for a price: `1,367.50` has no grouping; `1367.50`.
String price(Object? value) {
  final d = _num(value);
  if (d == null) return '—';
  return d.toStringAsFixed(2);
}

/// Two decimals with a percent sign: `0.29%`, `-0.03%`.
String pct(Object? value) {
  final d = _num(value);
  if (d == null) return '—';
  return '${d.toStringAsFixed(2)}%';
}
