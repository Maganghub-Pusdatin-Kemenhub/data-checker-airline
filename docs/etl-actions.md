# Katalog aksi ETL dan pembacaan diagnostik

Worker mencatat waktu setiap operasi fungsional serta setiap kejadian I/O. Satu span adalah rentang waktu bernama; span anak mencatat bagian dari pekerjaan induknya. Lihat `data_pipeline.md` untuk urutan lengkap dan `runbook.md` untuk menjalankannya. Tabel ini memetakan nama log ke kode yang dapat diaudit.

`etl_trace.py` tidak mengaktifkan logging saat modul domain dipakai sendiri. Worker CLI mengaktifkan `Trace`; pemanggil `worker.run()` langsung harus membuka `Trace` bila memerlukan catatan. File trace adalah diagnostik dan tidak pernah dibaca dashboard. Startup interpreter dan import modul terjadi sebelum usaha ETL dan belum diprofilkan; validasi argumen sampai cleanup koneksi dicatat. Konfigurasi `.env` dimuat ketika modul diimpor; span `prepare.configuration` mencatat pemilihan sumber dari konfigurasi yang sudah dimuat.

Loop dalam memori, seperti semua entri kebangsaan atau semua payload penerbangan, dicatat satu kali sebagai pekerjaan kelompok. Operasi serialisasi per rekaman termasuk durasi loop payload; tidak dibuat jutaan baris log per field. Konversi kolom numerik dicatat per kolom. Setiap batch SQL mempunyai `batch_no` dan `count`; setiap chunk sumber mempunyai `bytes`. Tiap kueri memiliki `statement_id`, yaitu hash teks SQL tanpa parameter, sehingga kueri berulang dapat dicocokkan tanpa mencatat rahasia. Kueri, COMMIT, ROLLBACK, pelepasan lock, dan close tetap dicatat saat gagal.

| Nama span (ekspresi untuk nama dinamis) | Lokasi | Pekerjaan di dalamnya |
|---|---|---|
| `'source.authenticate'` | `backend/dev/fake_hubnet.py:89` | `fungsi _cek_kredensial` |
| `'source.month.select'` | `backend/dev/fake_hubnet.py:151` | `month = form['month'][0]` |
| `'source.http.complete'` | `backend/dev/fake_hubnet.py:80` | `await self.inner(scope, receive, timed_send)` |
| `'source.file.open'` | `backend/dev/fake_hubnet.py:166` | `source = open(path, 'rb')` |
| `'source.http.send'` | `backend/dev/fake_hubnet.py:78` | `await send(message)` |
| `'source.file.close'` | `backend/dev/fake_hubnet.py:179` | `source.close()` |
| `'source.file.read'` | `backend/dev/fake_hubnet.py:172` | `chunk = source.read(1 << 20)` |
| `'read.mysql.connect'` | `backend/src/db/read.py:10` | `conn = connection.connect()` |
| `'db.write.recover_interrupted'` | `backend/src/db/write.py:60` | `fungsi recover_interrupted` |
| `'db.write.start_run'` | `backend/src/db/write.py:72` | `fungsi start_run` |
| `'db.write.progress'` | `backend/src/db/write.py:91` | `fungsi progress` |
| `'db.write.fail_run'` | `backend/src/db/write.py:102` | `fungsi fail_run` |
| `'db.write.validate_month'` | `backend/src/db/write.py:141` | `fungsi validate_month` |
| `'db.write.payloads'` | `backend/src/db/write.py:156` | `fungsi payloads` |
| `'db.write.publish'` | `backend/src/db/write.py:217` | `fungsi publish` |
| `'db.write.recover_interrupted.assert_lock'` | `backend/src/db/write.py:61` | `assert_lock(conn)` |
| `'db.write.recover_interrupted.execute'` | `backend/src/db/write.py:63` | `execute(conn, "UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6),\n            phase='Terputus', error_message='Worker sebelumny` |
| `'db.write.recover_interrupted.conn_commit'` | `backend/src/db/write.py:67` | `conn.commit()` |
| `'db.write.start_run.assert_lock'` | `backend/src/db/write.py:73` | `assert_lock(conn)` |
| `'db.write.start_run.check_not_isinstance_month_date_or_month_day_1'` | `backend/src/db/write.py:75` | `if not isinstance(month, date) or month.day != 1:` |
| `'db.write.start_run.run_id'` | `backend/src/db/write.py:78` | `run_id = str(uuid4())` |
| `'db.write.start_run.execute'` | `backend/src/db/write.py:80` | `execute(conn, "INSERT INTO runs\n            (run_id, period_month, source, status, started_at, schema_version)\n            VALUES (%s,%s,%` |
| `'db.write.start_run.conn_commit'` | `backend/src/db/write.py:85` | `conn.commit()` |
| `'db.write.progress.assert_lock'` | `backend/src/db/write.py:92` | `assert_lock(conn)` |
| `'db.write.progress.execute'` | `backend/src/db/write.py:94` | `execute(conn, "UPDATE runs SET phase=%s, progress_pct=%s\n            WHERE run_id=%s AND status='running'", (phase, pct, run_id))` |
| `'db.write.progress.conn_commit'` | `backend/src/db/write.py:97` | `conn.commit()` |
| `'db.write.fail_run.conn_rollback'` | `backend/src/db/write.py:103` | `conn.rollback()` |
| `'db.write.fail_run.assert_lock'` | `backend/src/db/write.py:105` | `assert_lock(conn)` |
| `'db.write.fail_run.execute'` | `backend/src/db/write.py:107` | `execute(conn, "UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6),\n            phase='Gagal', error_message=%s WHERE run_id=%s A` |
| `'db.write.fail_run.conn_commit'` | `backend/src/db/write.py:111` | `conn.commit()` |
| `'db.write.validate_month.check_frame_empty'` | `backend/src/db/write.py:142` | `if frame.empty:` |
| `'db.write.validate_month.dates'` | `backend/src/db/write.py:145` | `dates = frame['FLT_DATE'].dropna()` |
| `'db.write.validate_month.check_dates_empty'` | `backend/src/db/write.py:147` | `if dates.empty:` |
| `'db.write.validate_month.check__dates_dt_year_month_year_dates_dt_month_month_month_a'` | `backend/src/db/write.py:150` | `if ((dates.dt.year != month.year) / (dates.dt.month != month.month)).any():` |
| `'db.write.payloads.frame_flags_nat'` | `backend/src/db/write.py:158` | `frame, flags, nat = (checked.frame, checked.flags, checked.nationalities)` |
| `'db.write.payloads.check_not_frame_index_equals_flags_index_or_not_frame_index_'` | `backend/src/db/write.py:160` | `if not frame.index.equals(flags.index) or not frame.index.is_unique:` |
| `'db.write.payloads.is_finding'` | `backend/src/db/write.py:163` | `is_finding = ~flags['LENGKAP'] / flags['ISI'].ne('Valid') / flags['DUP']` |
| `'db.write.payloads.display'` | `backend/src/db/write.py:165` | `display = {}` |
| `'db.write.payloads.loop__mask_name'` | `backend/src/db/write.py:167` | `for mask, name in ((is_finding, 'findings'), (~is_finding, 'valid_rows')):` |
| `'db.write.payloads.check_report_kpis_total_len_frame_or_report_kpis_total_findi'` | `backend/src/db/write.py:173` | `if report['kpis']['total'] != len(frame) or report['kpis']['total_findings'] != int(is_finding.sum()):` |
| `'db.write.payloads.positions'` | `backend/src/db/write.py:176` | `positions = {idx: pos for pos, idx in enumerate(frame.index, 1)}` |
| `'db.write.payloads.flights_flag_rows_nationality'` | `backend/src/db/write.py:178` | `flights, flag_rows, nationality = ([], [], [])` |
| `'db.write.payloads.loop__idx_row'` | `backend/src/db/write.py:180` | `for idx, row in frame.iterrows():` |
| `'db.write.payloads.entries'` | `backend/src/db/write.py:194` | `entries = {}` |
| `'db.write.payloads.loop_row'` | `backend/src/db/write.py:196` | `for row in nat.itertuples(index=False):` |
| `'db.write.payloads.summaries'` | `backend/src/db/write.py:203` | `summaries = [(run_id, 'global', 'global', None, None, as_json({k: report[k] for k in ('kpis', 'metrics', 'insights', 'findings_total_by_airl` |
| `'db.write.payloads.loop__key_scope'` | `backend/src/db/write.py:206` | `for key, scope in (('scorecard', 'airline'), ('daily', 'day'), ('daily_by_airline', 'day_airline')):` |
| `'db.write.publish.assert_lock'` | `backend/src/db/write.py:219` | `assert_lock(conn)` |
| `'domain.findings._peta_nat'` | `backend/src/domain/findings.py:86` | `fungsi _peta_nat` |
| `'domain.findings._peta_dup'` | `backend/src/domain/findings.py:109` | `fungsi _peta_dup` |
| `'domain.findings.build'` | `backend/src/domain/findings.py:168` | `fungsi build` |
| `'domain.findings.build_valid'` | `backend/src/domain/findings.py:191` | `fungsi build_valid` |
| `'domain.findings.sample'` | `backend/src/domain/findings.py:210` | `fungsi sample` |
| `'domain.insights.build'` | `backend/src/domain/insights.py:21` | `fungsi build` |
| `'domain.labels.classify'` | `backend/src/domain/labels.py:9` | `fungsi classify` |
| `'domain.labels.duplicate_mask'` | `backend/src/domain/labels.py:32` | `fungsi duplicate_mask` |
| `'domain.scorecard.build'` | `backend/src/domain/scorecard.py:99` | `fungsi build` |
| `'domain.scorecard.global_metrics'` | `backend/src/domain/scorecard.py:182` | `fungsi global_metrics` |
| `'domain.scorecard.daily'` | `backend/src/domain/scorecard.py:197` | `fungsi daily` |
| `'domain.scorecard.daily_by_airline'` | `backend/src/domain/scorecard.py:247` | `fungsi daily_by_airline` |
| `'domain.spec_rules.evaluate'` | `backend/src/domain/spec_rules.py:27` | `fungsi evaluate` |
| `'domain.spec_rules.evaluate.loop_c'` | `backend/src/domain/spec_rules.py:28` | `for c in NUM_COLS:` |
| `'domain.spec_rules.evaluate.f'` | `backend/src/domain/spec_rules.py:33` | `F = pd.DataFrame(index=df.index)` |
| `'domain.spec_rules.evaluate.hour'` | `backend/src/domain/spec_rules.py:35` | `hour = df['AIRCRAFT_HOUR'].astype(str).str.strip()` |
| `'domain.spec_rules.evaluate.hour_present'` | `backend/src/domain/spec_rules.py:37` | `hour_present = df['AIRCRAFT_HOUR'].notna() & (hour != '')` |
| `'domain.spec_rules.evaluate.f_miss_flt_number'` | `backend/src/domain/spec_rules.py:42` | `F['MISS_FLT_NUMBER'] = ~_present(df, 'FLT_NUMBER')` |
| `'domain.spec_rules.evaluate.f_miss_flt_date'` | `backend/src/domain/spec_rules.py:44` | `F['MISS_FLT_DATE'] = df['FLT_DATE'].isna()` |
| `'domain.spec_rules.evaluate.f_miss_ori'` | `backend/src/domain/spec_rules.py:46` | `F['MISS_ORI'] = ~_present(df, 'ORI')` |
| `'domain.spec_rules.evaluate.f_miss_dest'` | `backend/src/domain/spec_rules.py:48` | `F['MISS_DEST'] = ~_present(df, 'DEST')` |
| `'domain.spec_rules.evaluate.f_miss_hour'` | `backend/src/domain/spec_rules.py:50` | `F['MISS_HOUR'] = ~hour_present` |
| `'domain.spec_rules.evaluate.loop__nama_kolom'` | `backend/src/domain/spec_rules.py:52` | `for nama, kolom in (('DIST', 'DISTANCE'), ('PCF', 'PCF'), ('SEAT', 'PASSENGER_SEAT'), ('PAX', 'PASSENGER')):` |
| `'domain.spec_rules.evaluate.detail'` | `backend/src/domain/spec_rules.py:60` | `detail = df['PASSENGER_DETAIL']` |
| `'domain.spec_rules.evaluate.jumlah_entri'` | `backend/src/domain/spec_rules.py:62` | `jumlah_entri = detail.apply(lambda d: len(d) if isinstance(d, list) else 0)` |
| `'domain.spec_rules.evaluate.ada_detail'` | `backend/src/domain/spec_rules.py:64` | `ada_detail = detail.notna() & (jumlah_entri > 0)` |
| `'domain.spec_rules.evaluate.f_miss_detail'` | `backend/src/domain/spec_rules.py:66` | `F['MISS_DETAIL'] = ~ada_detail` |
| `'domain.spec_rules.evaluate.rows'` | `backend/src/domain/spec_rules.py:69` | `rows = []` |
| `'domain.spec_rules.evaluate.loop__row_idx_det'` | `backend/src/domain/spec_rules.py:71` | `for row_idx, det in detail.items():` |
| `'domain.spec_rules.evaluate.nat'` | `backend/src/domain/spec_rules.py:85` | `nat = pd.DataFrame(rows)` |
| `'domain.spec_rules.evaluate.check_nat_empty'` | `backend/src/domain/spec_rules.py:87` | `if nat.empty:` |
| `'domain.spec_rules.evaluate.nat_spec_ok'` | `backend/src/domain/spec_rules.py:90` | `nat['spec_ok'] = nat['raw'].str.upper().isin(ISO2)` |
| `'domain.spec_rules.evaluate.nat_mapped'` | `backend/src/domain/spec_rules.py:92` | `nat['mapped'] = nat['raw'].map(map_nationality)` |
| `'domain.spec_rules.evaluate.nat_pax_notnum'` | `backend/src/domain/spec_rules.py:94` | `nat['pax_notnum'] = nat['pax_present'] & nat['pax'].isna()` |
| `'domain.spec_rules.evaluate.nat_pax_negatif'` | `backend/src/domain/spec_rules.py:96` | `nat['pax_negatif'] = nat['pax'].notna() & (nat['pax'] < 0)` |
| `'domain.spec_rules.evaluate.nat_idx'` | `backend/src/domain/spec_rules.py:98` | `nat_idx = nat['idx'] if len(nat) else pd.Series(dtype=df.index.dtype)` |
| `'domain.spec_rules.evaluate.iso_all'` | `backend/src/domain/spec_rules.py:100` | `iso_all = nat['spec_ok'].groupby(nat_idx).all().reindex(df.index).eq(True)` |
| `'domain.spec_rules.evaluate.pax_all'` | `backend/src/domain/spec_rules.py:102` | `pax_all = nat['pax_present'].groupby(nat_idx).all().reindex(df.index).eq(True)` |
| `'domain.spec_rules.evaluate.pax_notnum'` | `backend/src/domain/spec_rules.py:104` | `pax_notnum = nat['pax_notnum'].groupby(nat_idx).any().reindex(df.index).eq(True)` |
| `'domain.spec_rules.evaluate.pax_neg'` | `backend/src/domain/spec_rules.py:106` | `pax_neg = nat['pax_negatif'].groupby(nat_idx).any().reindex(df.index).eq(True)` |
| `'domain.spec_rules.evaluate.f_format_nat'` | `backend/src/domain/spec_rules.py:111` | `F['FORMAT_NAT'] = ada_detail & ~iso_all` |
| `'domain.spec_rules.evaluate.f_format_hour'` | `backend/src/domain/spec_rules.py:113` | `F['FORMAT_HOUR'] = hour_present & ~hour.str.match('^\\d{2}:\\d{2}$')` |
| `'domain.spec_rules.evaluate.f_format_num_paxnat'` | `backend/src/domain/spec_rules.py:115` | `F['FORMAT_NUM_PAXNAT'] = ada_detail & pax_notnum` |
| `'domain.spec_rules.evaluate.f_miss_paxnat'` | `backend/src/domain/spec_rules.py:117` | `F['MISS_PAXNAT'] = ada_detail & ~pax_all` |
| `'domain.spec_rules.evaluate.f_warn_pcf_zero'` | `backend/src/domain/spec_rules.py:122` | `F['WARN_PCF_ZERO'] = df['PCF_N'].notna() & (df['PCF_N'] <= 0)` |
| `'domain.spec_rules.evaluate.f_warn_dist_zero'` | `backend/src/domain/spec_rules.py:124` | `F['WARN_DIST_ZERO'] = df['DISTANCE_N'] == 0` |
| `'domain.spec_rules.evaluate.f_warn_pax_over_seat'` | `backend/src/domain/spec_rules.py:126` | `F['WARN_PAX_OVER_SEAT'] = df['PASSENGER_N'].notna() & df['PASSENGER_SEAT_N'].notna() & (df['PASSENGER_N'] > df['PASSENGER_SEAT_N'])` |
| `'domain.spec_rules.evaluate.f_warn_paxnat_neg'` | `backend/src/domain/spec_rules.py:129` | `F['WARN_PAXNAT_NEG'] = ada_detail & pax_neg` |
| `'domain.spec_rules.evaluate.det_sum'` | `backend/src/domain/spec_rules.py:132` | `det_sum = nat['pax'].groupby(nat_idx).sum().reindex(df.index) if len(nat) else pd.Series(index=df.index, dtype=float)` |
| `'domain.spec_rules.evaluate.f_warn_sum_mismatch'` | `backend/src/domain/spec_rules.py:135` | `F['WARN_SUM_MISMATCH'] = ada_detail & (det_sum.fillna(-1) != df['PASSENGER_N'])` |
| `'sql.cursor.close'` | `backend/src/etl_trace.py:115` | `return self.cursor.__exit__(*args)` |
| `'sql.' + kind` | `backend/src/etl_trace.py:121` | `return self.cursor.execute(sql, params)` |
| `'sql.insert.' + table` | `backend/src/etl_trace.py:127` | `return self.cursor.executemany(sql, params)` |
| `'sql.fetchall'` | `backend/src/etl_trace.py:131` | `result = self.cursor.fetchall()` |
| `'sql.fetchone'` | `backend/src/etl_trace.py:137` | `return self.cursor.fetchone()` |
| `'sql.cursor.open'` | `backend/src/etl_trace.py:150` | `return TimedCursor(self.conn.cursor(*args, **kwargs), self)` |
| `'sql.commit'` | `backend/src/etl_trace.py:154` | `return self.conn.commit()` |
| `'sql.rollback'` | `backend/src/etl_trace.py:158` | `return self.conn.rollback()` |
| `'sql.connection.close'` | `backend/src/etl_trace.py:162` | `return self.conn.close()` |
| `operation` | `backend/src/etl_trace.py:96` | `return fn(*args, **kwargs)` |
| `'ingest.file_loader.normalize'` | `backend/src/ingest/file_loader.py:78` | `fungsi normalize` |
| `'ingest.file_loader.periksa_siap_diperiksa'` | `backend/src/ingest/file_loader.py:140` | `fungsi periksa_siap_diperiksa` |
| `'ingest.file_loader.load'` | `backend/src/ingest/file_loader.py:157` | `fungsi load` |
| `'ingest.file_loader.normalize.check_records_is_none'` | `backend/src/ingest/file_loader.py:85` | `if records is None:` |
| `'ingest.file_loader.normalize.check_not_isinstance_records_list_tuple'` | `backend/src/ingest/file_loader.py:88` | `if not isinstance(records, (list, tuple)):` |
| `'ingest.file_loader.normalize.check_len_records_0'` | `backend/src/ingest/file_loader.py:93` | `if len(records) == 0:` |
| `'ingest.file_loader.normalize.check_not_all_isinstance_r_dict_for_r_in_records'` | `backend/src/ingest/file_loader.py:96` | `if not all((isinstance(r, dict) for r in records)):` |
| `'ingest.file_loader.normalize.df'` | `backend/src/ingest/file_loader.py:100` | `df = pd.DataFrame(list(records)).rename(columns=RENAME)` |
| `'ingest.file_loader.normalize.kembar'` | `backend/src/ingest/file_loader.py:103` | `kembar = df.columns[df.columns.duplicated()].tolist()` |
| `'ingest.file_loader.normalize.check_kembar'` | `backend/src/ingest/file_loader.py:105` | `if kembar:` |
| `'ingest.file_loader.normalize.hilang'` | `backend/src/ingest/file_loader.py:111` | `hilang = [c for c in WAJIB if c not in df.columns]` |
| `'ingest.file_loader.normalize.check_hilang'` | `backend/src/ingest/file_loader.py:113` | `if hilang:` |
| `'ingest.file_loader.normalize.loop_c'` | `backend/src/ingest/file_loader.py:119` | `for c in OPSIONAL:` |
| `'ingest.file_loader.normalize.df_11'` | `backend/src/ingest/file_loader.py:126` | `df = df[KOLOM].reset_index(drop=True)` |
| `'ingest.file_loader.normalize.df_flt_date'` | `backend/src/ingest/file_loader.py:130` | `df['FLT_DATE'] = pd.to_datetime(df['FLT_DATE'], errors='coerce', format='mixed')` |
| `'ingest.file_loader.normalize.loop_c_13'` | `backend/src/ingest/file_loader.py:132` | `for c in NUM_COLS:` |
| `'ingest.file_loader.periksa_siap_diperiksa.check_df_empty'` | `backend/src/ingest/file_loader.py:147` | `if df.empty:` |
| `'ingest.file_loader.periksa_siap_diperiksa.check_not_df_flt_date_notna_any'` | `backend/src/ingest/file_loader.py:150` | `if not df['FLT_DATE'].notna().any():` |
| `'ingest.file_loader.load.with_open'` | `backend/src/ingest/file_loader.py:159` | `with open(path, encoding='utf-8') as berkas:` |
| `'ingest.file_loader.load.df'` | `backend/src/ingest/file_loader.py:162` | `df = normalize(isi)` |
| `'normalize.numeric.' + c` | `backend/src/ingest/file_loader.py:134` | `df[c + '_N'] = pd.to_numeric(df[c], errors='coerce')` |
| `'extract.http.client.open'` | `backend/src/ingest/hubnet_client.py:108` | `client = _client()` |
| `'extract.http.request_headers'` | `backend/src/ingest/hubnet_client.py:111` | `response = client.send(client.build_request('POST', '/nle-udara/get-data-pax-airlines', data={'month': month}, headers=headers), stream=True` |
| `'extract.http.client.close'` | `backend/src/ingest/hubnet_client.py:132` | `client.close()` |
| `'extract.http.status'` | `backend/src/ingest/hubnet_client.py:116` | `response.raise_for_status()` |
| `'extract.http.body'` | `backend/src/ingest/hubnet_client.py:118` | `response.read()` |
| `'extract.json.decode'` | `backend/src/ingest/hubnet_client.py:121` | `records = response.json()` |
| `'extract.source.shape'` | `backend/src/ingest/hubnet_client.py:123` | `if not isinstance(records, list) or not records or (not all((isinstance(r, dict) for r in records))):` |
| `'extract.http.response.close'` | `backend/src/ingest/hubnet_client.py:129` | `response.close()` |
| `'pipeline.reports.build'` | `backend/src/pipeline/reports.py:14` | `fungsi build` |
| `'pipeline.reports.build.df_f_nat'` | `backend/src/pipeline/reports.py:15` | `df, F, nat = (checked.frame, checked.flags, checked.nationalities)` |
| `'pipeline.reports.build.notify'` | `backend/src/pipeline/reports.py:17` | `notify = progress or (lambda phase, pct: None)` |
| `'pipeline.reports.build.notify_2'` | `backend/src/pipeline/reports.py:19` | `notify('Menghitung skor dan tren', 55)` |
| `'pipeline.reports.build.sc'` | `backend/src/pipeline/reports.py:21` | `sc = scorecard_mod.build(df, F, nat)` |
| `'pipeline.reports.build.metrics'` | `backend/src/pipeline/reports.py:23` | `metrics = scorecard_mod.global_metrics(df, F)` |
| `'pipeline.reports.build.daily'` | `backend/src/pipeline/reports.py:25` | `daily = scorecard_mod.daily(df, F)` |
| `'pipeline.reports.build.daily_by_airline'` | `backend/src/pipeline/reports.py:27` | `daily_by_airline = scorecard_mod.daily_by_airline(df, F)` |
| `'pipeline.reports.build.notify_7'` | `backend/src/pipeline/reports.py:29` | `notify('Menyusun temuan', 70)` |
| `'pipeline.reports.build.finds_finds_by_airline'` | `backend/src/pipeline/reports.py:31` | `finds, finds_by_airline = findings_mod.build(df, F, nat)` |
| `'pipeline.reports.build.valid_rows'` | `backend/src/pipeline/reports.py:33` | `valid_rows = findings_mod.build_valid(df, F, nat)` |
| `'pipeline.reports.build.notify_10'` | `backend/src/pipeline/reports.py:35` | `notify('Menyusun insight', 85)` |
| `'pipeline.reports.build.insights'` | `backend/src/pipeline/reports.py:37` | `insights = insights_mod.build(df, F, metrics, sc)` |
| `'pipeline.reports.build.base'` | `backend/src/pipeline/reports.py:40` | `base = ~F['DUP']` |
| `'pipeline.reports.build.kpis'` | `backend/src/pipeline/reports.py:42` | `kpis = {'total': int(len(df)), 'base': int(base.sum()), 'lengkap': int((F['LENGKAP'] & base).sum()), 'tidak_lengkap': int((~F['LENGKAP'] & b` |
| `'pipeline.reports.build.sc_rows'` | `backend/src/pipeline/reports.py:64` | `sc_rows = [{k: _bersih(v) for k, v in r.items()} for r in sc.to_dict('records')]` |
| `'pipeline.reports.build.check__ref_id_in_df_columns_and_pd_to_numeric_df_ref_id_erro'` | `backend/src/pipeline/reports.py:70` | `if 'ref_id' in df.columns and pd.to_numeric(df['ref_id'], errors='coerce').notna().any():` |
| `'pipeline.rows.build'` | `backend/src/pipeline/rows.py:23` | `fungsi build` |
| `'pipeline.rows.build.check_not_frame_index_is_unique'` | `backend/src/pipeline/rows.py:24` | `if not frame.index.is_unique:` |
| `'pipeline.rows.build.frame'` | `backend/src/pipeline/rows.py:28` | `frame = frame.copy(deep=True)` |
| `'pipeline.rows.build.check_progress'` | `backend/src/pipeline/rows.py:30` | `if progress:` |
| `'pipeline.rows.build.flags_nationalities'` | `backend/src/pipeline/rows.py:33` | `flags, nationalities = spec_rules.evaluate(frame)` |
| `'pipeline.rows.build.check_progress_4'` | `backend/src/pipeline/rows.py:35` | `if progress:` |
| `'pipeline.rows.build.flags'` | `backend/src/pipeline/rows.py:38` | `flags = labels.classify(flags)` |
| `'pipeline.rows.build.flags_dup'` | `backend/src/pipeline/rows.py:40` | `flags['DUP'] = labels.duplicate_mask(frame)` |
| `'mysql.connect'` | `backend/src/worker.py:19` | `conn = connect()` |
| `'prepare.arguments'` | `backend/src/worker.py:92` | `args = parser.parse_args(argv)` |
| `'prepare.configuration'` | `backend/src/worker.py:95` | `source_name = 'hubnet' if args.hubnet else 'file'` |
| `'etl.attempt'` | `backend/src/worker.py:112` | `code = _main(argv)` |
