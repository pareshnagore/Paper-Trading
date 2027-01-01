import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'price_chart.dart';

/// Candles from Upstox REST for one instrument: daily, weekly and intraday frames, with the
/// view paging back as the user drags left.
///
/// The data lives on the backend (`GET /candles/...`), which asks Upstox on every new window and
/// folds the live price into the bar in progress. There is no local candle store: with no token
/// the chart is simply empty and says so.
class ChartPage extends StatefulWidget {
  const ChartPage({super.key, required this.api, required this.instrumentKey, required this.symbol});
  final Api api;
  final String instrumentKey;
  final String symbol;

  @override
  State<ChartPage> createState() => _ChartPageState();
}

class _ChartPageState extends State<ChartPage> {
  /// label shown on the switcher -> (interval the backend knows, bars to load, live?)
  static const _frames = <String, ({String interval, int bars})>{
    '5m': (interval: '5m', bars: 375),
    '15m': (interval: '15m', bars: 125),
    '75m': (interval: '75m', bars: 120),
    'D': (interval: 'day', bars: 90),
    'W': (interval: 'week', bars: 90),
  };

  /// The chart re-reads its newest window so the bar in progress keeps moving.
  static const _refreshEvery = Duration(seconds: 30);

  /// Whether the session can produce a new bar: Monday to Friday, 09:15 to 15:35 IST. Read from
  /// the phone's clock, which is IST; outside this window the timer stays silent instead of
  /// re-fetching a closed market all night. (A trading holiday still ticks, harmlessly.)
  static bool _sessionLikelyOpen() {
    final ist = DateTime.now().toUtc().add(const Duration(hours: 5, minutes: 30));
    if (ist.weekday > DateTime.friday) return false;
    final minutes = ist.hour * 60 + ist.minute;
    return minutes >= 9 * 60 + 15 && minutes <= 15 * 60 + 35;
  }

  String _label = 'D';
  List<ChartBar> _bars = [];
  List<ChartFill> _fills = const [];
  List<ChartLevel> _levels = const [];
  bool _loading = true;
  bool _askingOlder = false;
  /// Set when Upstox stops returning older bars: the page stops asking until the frame changes,
  /// otherwise dragging at the left edge would fire a request per frame.
  bool _noMoreHistory = false;
  String? _error;
  Timer? _timer;

  ({String interval, int bars}) get _frame => _frames[_label]!;

  @override
  void initState() {
    super.initState();
    _load();
    _loadMarks();
    _syncTimer();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _syncTimer() {
    _timer?.cancel();
    // Every frame refreshes, the day and week ones included: today's candle is a bar in progress
    // too, and one broker call per 30 s is what the intraday frames already cost. Ticking costs
    // nothing when the market is shut, which keeps the timer alive for the next open.
    _timer = Timer.periodic(_refreshEvery, (_) {
      if (_sessionLikelyOpen()) _refreshNewest();
    });
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final body = await widget.api.candles(widget.instrumentKey,
          interval: _frame.interval, bars: _frame.bars);
      final fresh = _parse(body);
      if (!mounted) return;
      setState(() {
        _bars = fresh;
        _loading = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = _message(e);
      });
    }
  }

  /// Fill dots and entry/exit lines: every trade of this instrument, in any portfolio. A
  /// failed read leaves the chart unmarked instead of breaking the candles.
  Future<void> _loadMarks() async {
    try {
      final body = await widget.api.fills(widget.instrumentKey);
      if (!mounted) return;
      setState(() {
        _fills = [
          for (final row in (body['fills'] as List? ?? const []))
            ChartFill.fromJson(Map<String, dynamic>.from(row as Map)),
        ];
        _levels = [
          for (final row in (body['levels'] as List? ?? const []))
            ChartLevel.fromJson(Map<String, dynamic>.from(row as Map)),
        ];
      });
    } on ApiException {
      // no marks is fine: the chart still shows the candles
    }
  }

  /// Replace or extend the newest bars, keeping everything already paged back.
  Future<void> _refreshNewest({bool bypassCache = false}) async {
    if (_loading || _askingOlder) return;
    try {
      final body = await widget.api.candles(widget.instrumentKey,
          interval: _frame.interval, bars: _frame.bars, fresh: bypassCache);
      final fresh = _parse(body);
      if (!mounted || fresh.isEmpty) return;
      final byTime = {for (final b in _bars) b.time: b};
      for (final b in fresh) {
        byTime[b.time] = b;
      }
      final merged = byTime.values.toList()..sort((a, b) => a.time.compareTo(b.time));
      setState(() => _bars = merged);
      await _loadMarks(); // a fill that just happened gets its dot on the next tick
    } on ApiException {
      // A failed refresh leaves the last good chart on screen; the next tick tries again.
    }
  }

  Future<void> _loadOlder() async {
    if (_askingOlder || _noMoreHistory || _bars.isEmpty) return;
    _askingOlder = true;
    try {
      final body = await widget.api.candles(widget.instrumentKey,
          interval: _frame.interval, bars: _frame.bars, before: _istDate(_bars.first.time));
      final older = _parse(body).where((b) => b.time < _bars.first.time).toList();
      if (!mounted) return;
      if (older.isEmpty) {
        _noMoreHistory = true; // nothing older exists; stop asking until the frame changes
        return;
      }
      final byTime = <int, ChartBar>{};
      for (final b in older) {
        byTime[b.time] = b;
      }
      for (final b in _bars) {
        byTime[b.time] = b;
      }
      final merged = byTime.values.toList()..sort((a, b) => a.time.compareTo(b.time));
      setState(() => _bars = merged);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = _message(e));
    } finally {
      _askingOlder = false;
    }
  }

  void _pick(String label) {
    if (label == _label) {
      // Tapping the frame already showing re-reads it: a day or week chart has no live timer, so
      // this is how the owner pulls the latest bar. Merging rather than reloading keeps his place
      // when he has paged back.
      _refreshNewest(bypassCache: true);
      return;
    }
    setState(() {
      _label = label;
      _bars = [];
      _askingOlder = false;
      _noMoreHistory = false;
    });
    _load();
    _syncTimer();
  }

  List<ChartBar> _parse(Map<String, dynamic> body) => [
        for (final row in (body['bars'] as List? ?? const []))
          ChartBar.fromJson(Map<String, dynamic>.from(row as Map)),
      ];

  String _message(ApiException e) {
    if (e.status == 401) return "Charts need today's Upstox token. Paste it to load candles.";
    return e.message;
  }

  /// The date to page back from: the oldest loaded bar, in IST.
  static String _istDate(int ms) {
    final d = DateTime.fromMillisecondsSinceEpoch(ms, isUtc: true)
        .add(const Duration(hours: 5, minutes: 30));
    return '${d.year.toString().padLeft(4, '0')}-'
        '${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(widget.symbol, style: tt.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
            Text(_frame.interval, style: tt.labelSmall),
          ],
        ),
      ),
      body: Column(children: [
        Expanded(
          child: Stack(children: [
            if (_bars.isNotEmpty)
              PriceChart(bars: _bars, onNeedOlder: _loadOlder, fills: _fills, levels: _levels)
            else if (_loading)
              const Center(child: CircularProgressIndicator())
            else
              Center(
                child: Padding(
                  padding: const EdgeInsets.all(28),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Icon(_error == null ? Icons.show_chart : Icons.lock_clock,
                        size: 40, color: scheme.outline),
                    const SizedBox(height: 10),
                    Text(
                      _error ?? 'No candles for this symbol yet.',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: scheme.onSurfaceVariant),
                    ),
                  ]),
                ),
              ),
            if (_bars.isNotEmpty && _loading)
              const Positioned(top: 8, right: 12, child: SizedBox(
                  width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))),
          ]),
        ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 6, 12, 8),
            child: Row(children: [
              for (final label in _frames.keys)
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 3),
                    child: _FrameChip(
                      label: label,
                      selected: label == _label,
                      onTap: () => _pick(label),
                    ),
                  ),
                ),
            ]),
          ),
        ),
      ]),
    );
  }
}

class _FrameChip extends StatelessWidget {
  const _FrameChip({required this.label, required this.selected, required this.onTap});
  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Material(
      color: selected ? scheme.primary : scheme.surfaceContainerHighest,
      borderRadius: BorderRadius.circular(8),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(8),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 9),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontWeight: FontWeight.w700,
              fontSize: 13,
              color: selected ? scheme.onPrimary : scheme.onSurfaceVariant,
            ),
          ),
        ),
      ),
    );
  }
}
