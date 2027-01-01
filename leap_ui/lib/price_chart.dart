import 'package:flutter/material.dart';
import 'package:swm_chart/swm_chart.dart';

import 'theme.dart';

/// One candle exactly as the backend sent it.
///
/// The values are doubles because the chart engine turns them into pixels; nothing in this app
/// does money arithmetic with them, so the backend's decimal strings stay the only money source.
class ChartBar {
  const ChartBar({
    required this.time,
    required this.open,
    required this.high,
    required this.low,
    required this.close,
    required this.volume,
  });

  /// Epoch milliseconds; the engine wants seconds, so it is divided once, here.
  final int time;
  final double open;
  final double high;
  final double low;
  final double close;
  final double volume;

  factory ChartBar.fromJson(Map<String, dynamic> json) => ChartBar(
        time: (json['t'] as num).toInt(),
        open: _num(json['o']),
        high: _num(json['h']),
        low: _num(json['l']),
        close: _num(json['c']),
        volume: _num(json['v']),
      );
}

/// The chart engine reads every timestamp as UTC and formats it as UTC, with no timezone option
/// that covers the tick marks, the crosshair and the price line at once. The exchange's own wall
/// clock is what the user must read, so each bar is shifted by the IST offset on the way in: a
/// 15:25 bar reaches the engine as 15:25 UTC and prints as 15:25. Handing it the true epoch would
/// label that bar 09:55.
const _istOffsetSeconds = 5 * 3600 + 30 * 60;
int _engineTime(int epochMs) => (epochMs ~/ 1000) + _istOffsetSeconds;

double _num(Object? value) {
  if (value is num) return value.toDouble();
  return double.tryParse('${value ?? 0}') ?? 0;
}

/// One order's fills on the chart: which side, its quantity-weighted average fill price, and
/// the time of its last fill (epoch ms). Every trade of the instrument is included, so a repeat
/// buy or a partial exit is its own dot.
class ChartFill {
  const ChartFill({required this.isBuy, required this.price, required this.time});

  final bool isBuy;
  final double price;
  final int time;

  factory ChartFill.fromJson(Map<String, dynamic> json) => ChartFill(
        isBuy: json['side'] == 'BUY',
        price: _num(json['price']),
        time: (json['ts_ms'] as num).toInt(),
      );
}

/// A trade's average entry or exit price, drawn as a thin horizontal line across the pane.
class ChartLevel {
  const ChartLevel({required this.isEntry, required this.price});

  final bool isEntry;
  final double price;

  factory ChartLevel.fromJson(Map<String, dynamic> json) => ChartLevel(
        isEntry: json['kind'] == 'ENTRY',
        price: _num(json['price']),
      );
}

/// The price chart. This is the only file that knows the chart package exists, so the engine can
/// be replaced (for the upstream JS build in a WebView, say) by rewriting this widget alone.
///
/// [onNeedOlder] fires once each time the bar list grows, when the view is scrolled near the
/// oldest loaded bar — the page uses it to load an earlier window.
///
/// [fills] draws one dot per fill at its price, on the candle holding the fill time (green buy,
/// red sell). [levels] draws a thin horizontal line at each trade's average entry and exit
/// price, in the same colours. Both are drawn only where the loaded bars reach back to.
class PriceChart extends StatefulWidget {
  const PriceChart({
    super.key,
    required this.bars,
    this.onNeedOlder,
    this.fills = const [],
    this.levels = const [],
  });

  final List<ChartBar> bars;
  final VoidCallback? onNeedOlder;
  final List<ChartFill> fills;
  final List<ChartLevel> levels;

  @override
  State<PriceChart> createState() => _PriceChartState();
}

class _PriceChartState extends State<PriceChart> {
  static const _initialBarsInView = 60;

  late final ChartController _chart;
  late final CandlestickSeriesApi _candles;
  late final HistogramSeriesApi _volume;
  late final SeriesMarkersPlugin _markers;
  final List<PriceLineApi> _lines = [];
  bool _drawn = false;
  bool _askedOlder = false;

  @override
  void initState() {
    super.initState();
    _chart = ChartController(
      options: const ChartOptions(
        timeScale: TimeScaleOptions(
            timeVisible: true, secondsVisible: false, rightOffset: 4, barSpacing: 7),
        crosshair: CrosshairOptions(mode: CrosshairMode.magnet),
      ),
    );
    _candles = _chart.addCandlestickSeries(const CandlestickSeriesOptions(borderVisible: false));
    _markers = createSeriesMarkers(_candles);
    _volume = _chart.addHistogramSeries(const HistogramSeriesOptions(
      priceScaleId: 'volume',
      priceFormat: PriceFormat.volume(),
      lastValueVisible: false,
      priceLineVisible: false,
    ));
    // Volume sits in the bottom fifth of the pane, under the candles.
    _chart
        .priceScale('volume')
        .applyOptions(const PriceScaleOptions(scaleMargins: ScaleMargins(top: 0.8, bottom: 0)));
    _chart.timeScale().subscribeVisibleLogicalRangeChange(_onRangeChanged);
    _push(initial: true);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final scheme = Theme.of(context).colorScheme;
    _chart.applyOptions(ChartOptions(
      layout: LayoutOptions(
        backgroundColor: scheme.surface,
        textColor: scheme.onSurfaceVariant,
        attributionLogo: true,
      ),
      grid: const GridOptions(
        vertLines: GridLineOptions(color: Color(0x14202020)),
        horzLines: GridLineOptions(color: Color(0x14202020)),
      ),
      timeScale: const TimeScaleOptions(
          timeVisible: true, secondsVisible: false, rightOffset: 4, barSpacing: 7),
      crosshair: const CrosshairOptions(mode: CrosshairMode.magnet),
    ));
  }

  @override
  void didUpdateWidget(covariant PriceChart oldWidget) {
    super.didUpdateWidget(oldWidget);
    // A longer list means the page paged further back: keep the view where the user left it.
    final shift = _barsAddedBefore(oldWidget.bars);
    if (oldWidget.bars.length != widget.bars.length || shift > 0) _askedOlder = false;
    _push(shift: shift);
  }

  /// How many bars the new list holds before the old first bar (0 for a pure append).
  int _barsAddedBefore(List<ChartBar> previous) {
    if (previous.isEmpty || widget.bars.isEmpty) return 0;
    final oldFirst = previous.first.time;
    var count = 0;
    for (final bar in widget.bars) {
      if (bar.time >= oldFirst) break;
      count++;
    }
    return count == widget.bars.length ? 0 : count;
  }

  void _push({bool initial = false, int shift = 0}) {
    if (widget.bars.isEmpty) return;
    final range = _drawn ? _chart.timeScale().getVisibleLogicalRange() : null;
    _candles.setData([
      for (final b in widget.bars)
        CandlestickData(
            time: _engineTime(b.time), open: b.open, high: b.high, low: b.low, close: b.close),
    ]);
    final up = Brand.buy;
    final down = Brand.sell;
    _volume.setData([
      for (final b in widget.bars)
        HistogramData(
            time: _engineTime(b.time),
            value: b.volume,
            color: (b.close >= b.open ? up : down).withValues(alpha: 0.45)),
    ]);
    final last = widget.bars.length.toDouble();
    if (initial || range == null) {
      _chart.timeScale().setVisibleLogicalRange(
          LogicalRange(last - _initialBarsInView, last + 4));
    } else {
      _chart.timeScale()
          .setVisibleLogicalRange(LogicalRange(range.from + shift, range.to + shift));
    }
    _drawn = true;
    _drawMarks();
  }

  /// The bar a fill belongs to: the newest bar starting at or before the fill time. Fills
  /// older than the oldest loaded bar have no bar here and draw nothing until the page pages
  /// back that far.
  int? _barTimeFor(int fillMs) {
    int? found;
    for (final b in widget.bars) {
      if (b.time > fillMs) break;
      found = b.time;
    }
    return found;
  }

  /// Fill dots at their exact price on the candle of the fill, and a thin line per trade's
  /// average entry and exit price. Rebuilt with the bars, so paging back reveals older marks.
  void _drawMarks() {
    final markers = <SeriesMarker>[];
    for (final f in widget.fills) {
      final t = _barTimeFor(f.time);
      if (t == null) continue;
      markers.add(SeriesMarker(
        time: _engineTime(t),
        position: SeriesMarkerPosition.atPriceMiddle,
        shape: SeriesMarkerShape.circle,
        color: f.isBuy ? Brand.buy : Brand.sell,
        price: f.price,
      ));
    }
    _markers.setMarkers(markers);

    for (final line in _lines) {
      _candles.removePriceLine(line);
    }
    _lines.clear();
    // Two trades at the same average price share one line: a second copy would just darken it.
    final seen = <String>{};
    for (final lv in widget.levels) {
      final key = '${lv.isEntry ? 'E' : 'X'}:${lv.price.toStringAsFixed(2)}';
      if (!seen.add(key)) continue;
      _lines.add(_candles.createPriceLine(PriceLineOptions(
        price: lv.price,
        color: lv.isEntry ? Brand.buy : Brand.sell,
        lineWidth: 1,
        lineStyle: LineStyle.solid,
        title: lv.isEntry ? 'Entry' : 'Exit',
        id: key,
      )));
    }
  }

  void _onRangeChanged(LogicalRange? range) {
    if (range == null || _askedOlder || widget.onNeedOlder == null) return;
    if (range.from > 3) return;
    _askedOlder = true;
    widget.onNeedOlder!();
  }

  @override
  void dispose() {
    _chart.timeScale().unsubscribeVisibleLogicalRangeChange(_onRangeChanged);
    _markers.detach();
    _chart.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SwmChart(controller: _chart);
}
