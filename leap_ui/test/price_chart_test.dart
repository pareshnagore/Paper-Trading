import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:leap_ui/price_chart.dart';

/// The chart engine is a third-party package: this only proves our wrapper builds, paints and
/// tears down with real data, so a runtime API mismatch is caught before a phone build.
ChartBar _bar(int i, double price) => ChartBar(
      time: 1797000000000 + i * 900000,
      open: price,
      high: price + 5,
      low: price - 5,
      close: price + 2,
      volume: 1000.0 + i,
    );

void main() {
  testWidgets('paints candles and volume, then disposes cleanly', (tester) async {
    final bars = [for (var i = 0; i < 120; i++) _bar(i, 100 + i.toDouble())];
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: SizedBox(height: 400, child: PriceChart(bars: bars))),
    ));
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.takeException(), isNull);

    // A longer list (a page loaded) must not throw either.
    final more = [for (var i = -60; i < 120; i++) _bar(i, 90 + i.toDouble())];
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: SizedBox(height: 400, child: PriceChart(bars: more))),
    ));
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.takeException(), isNull);

    // Replacing the widget tears the controller down without a late-tick error.
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: SizedBox())));
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.takeException(), isNull);
  });
}
