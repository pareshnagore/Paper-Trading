import 'package:flutter_test/flutter_test.dart';
import 'package:leap_ui/format.dart';

/// The display rules the owner asked for: capital figures are whole rupees, prices keep two
/// decimals, percentages keep two.
void main() {
  test('capital figures are whole rupees with Indian grouping', () {
    expect(inr('499713.49'), '₹4,99,713');
    expect(inr('500000'), '₹5,00,000');
    expect(inr('-132.55'), '-₹133');
    expect(inr('0'), '₹0');
    expect(inr(null), '—');
    expect(inr('1234.4'), '₹1,234');
    expect(inr(999.6), '₹1,000');
  });

  test('gains carry a plus, losses a minus', () {
    expect(signedInr('1234'), '+₹1,234');
    expect(signedInr('-286.51'), '-₹287');
    expect(signedInr('0'), '₹0');
    expect(signedInr(null), '—');
  });

  test('prices keep two decimals and no rupee sign', () {
    expect(price('1367.5'), '1367.50');
    expect(price('250'), '250.00');
    expect(price('1234.5678'), '1234.57');
    expect(price(null), '—');
  });

  test('percentages keep two decimals', () {
    expect(pct('0.29'), '0.29%');
    expect(pct('-0.034'), '-0.03%');
    expect(pct(null), '—');
  });
}
