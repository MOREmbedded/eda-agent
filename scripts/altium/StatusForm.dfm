object StatusForm: TStatusForm
  Left = 200
  Top = 200
  BorderIcons = [biSystemMenu, biMinimize]
  BorderStyle = bsSizeable
  Caption = 'EDA Agent MCP'
  ClientHeight = 620
  ClientWidth = 380
  Color = $0027201A
  Constraints.MinHeight = 400
  Constraints.MinWidth = 396
  Font.Charset = DEFAULT_CHARSET
  Font.Color = $00EAE6E1
  Font.Height = -11
  Font.Name = 'Segoe UI'
  Font.Style = []
  ParentFont = False
  FormStyle = fsStayOnTop
  OldCreateOrder = False
  Position = poDesigned
  PixelsPerInch = 96
  TextHeight = 13
  OnClose = StatusFormClose
  object pnl_Header: TPanel
    Left = 0
    Top = 0
    Width = 380
    Height = 52
    Align = alTop
    BevelOuter = bvNone
    Color = $00130F0B
    object pnl_StatusDot: TPanel
      Left = 12
      Top = 8
      Width = 14
      Height = 20
      BevelOuter = bvNone
      Caption = #9679
      Color = $00130F0B
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $008AC062
      Font.Height = -13
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
    end
    object lbl_Status: TLabel
      Left = 32
      Top = 9
      Width = 90
      Height = 18
      AutoSize = False
      EllipsisPosition = epEndEllipsis
      Caption = 'Idle'
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -14
      Font.Name = 'Segoe UI Semibold'
      Font.Style = []
      ParentFont = False
    end
    object btn_Update: TPanel
      Left = 124
      Top = 6
      Width = 24
      Height = 22
      BevelOuter = bvNone
      Caption = #59542
      Color = $00130F0B
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $0045A8EB
      Font.Height = -12
      Font.Name = 'Segoe MDL2 Assets'
      Font.Style = []
      ParentFont = False
      TabOrder = 1
      Visible = False
      OnClick = btn_UpdateClick
      OnMouseEnter = btn_UpdateEnter
      OnMouseLeave = btn_UpdateLeave
    end
    object lbl_Version: TLabel
      Left = 32
      Top = 29
      Width = 118
      Height = 14
      AutoSize = False
      Caption = 'v?'
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -10
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      EllipsisPosition = epEndEllipsis
    end
    object btn_OpenWeb: TPanel
      Left = 156
      Top = 11
      Width = 30
      Height = 30
      BevelOuter = bvNone
      Caption = ''
      Color = $00332A22
      Cursor = crDefault
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 2
      OnClick = btn_OpenWebClick
      OnMouseEnter = btn_OpenWebEnter
      OnMouseLeave = btn_OpenWebLeave
      object ico_OpenWeb: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59252
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $009E958A
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        OnClick = btn_OpenWebClick
        OnMouseEnter = btn_OpenWebEnter
      end
    end
    object btn_Pause: TPanel
      Left = 196
      Top = 11
      Width = 30
      Height = 30
      BevelOuter = bvNone
      Caption = ''
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 3
      OnClick = btn_PauseClick
      OnMouseEnter = btn_PauseEnter
      OnMouseLeave = btn_PauseLeave
      object ico_Pause: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59241
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        OnClick = btn_PauseClick
        OnMouseEnter = btn_PauseEnter
      end
      object ico_Resume: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59240
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $001C1712
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        Visible = False
        OnClick = btn_PauseClick
        OnMouseEnter = btn_PauseEnter
      end
    end
    object btn_Renew: TPanel
      Left = 230
      Top = 11
      Width = 30
      Height = 30
      BevelOuter = bvNone
      Caption = ''
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 4
      OnClick = btn_RenewClick
      OnMouseEnter = btn_RenewEnter
      OnMouseLeave = btn_RenewLeave
      object ico_Renew: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59180
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        OnClick = btn_RenewClick
        OnMouseEnter = btn_RenewEnter
      end
    end
    object btn_ClearLog: TPanel
      Left = 264
      Top = 11
      Width = 30
      Height = 30
      BevelOuter = bvNone
      Caption = ''
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 5
      OnClick = btn_ClearLogClick
      OnMouseEnter = btn_ClearLogEnter
      OnMouseLeave = btn_ClearLogLeave
      object ico_ClearLog: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59213
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        OnClick = btn_ClearLogClick
        OnMouseEnter = btn_ClearLogEnter
      end
    end
    object btn_Saving: TPanel
      Left = 298
      Top = 11
      Width = 30
      Height = 30
      BevelOuter = bvNone
      Caption = ''
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 6
      OnClick = btn_SavingClick
      OnMouseEnter = btn_SavingEnter
      OnMouseLeave = btn_SavingLeave
      object ico_Saving: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59214
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        OnClick = btn_SavingClick
        OnMouseEnter = btn_SavingEnter
      end
    end
    object btn_Detach: TPanel
      Left = 338
      Top = 11
      Width = 30
      Height = 30
      BevelOuter = bvNone
      Caption = ''
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00637AFF
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 7
      OnClick = btn_DetachClick
      OnMouseEnter = btn_DetachEnter
      OnMouseLeave = btn_DetachLeave
      object ico_Detach: TLabel
        Left = 7
        Top = 7
        Width = 16
        Height = 16
        AutoSize = False
        Caption = #59368
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00637AFF
        Font.Height = -14
        Font.Name = 'Segoe MDL2 Assets'
        Font.Style = []
        ParentFont = False
        Transparent = True
        OnClick = btn_DetachClick
        OnMouseEnter = btn_DetachEnter
      end
    end
  end
  object pnl_KPIs: TPanel
    Left = 0
    Top = 52
    Width = 380
    Height = 64
    Align = alTop
    BevelOuter = bvNone
    Color = $0027201A
    object pnl_K1: TPanel
      Left = 12
      Top = 8
      Width = 88
      Height = 50
      BevelOuter = bvNone
      Color = $00332A22
      object lbl_LblUp: TLabel
        Left = 10
        Top = 7
        Width = 74
        Height = 13
        AutoSize = False
        Caption = 'UPTIME'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $009E958A
        Font.Height = -10
        Font.Name = 'Bahnschrift'
        Font.Style = []
        ParentFont = False
      end
      object lbl_ValUp: TLabel
        Left = 10
        Top = 21
        Width = 74
        Height = 24
        AutoSize = False
        Caption = '0s'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -19
        Font.Name = 'Bahnschrift SemiBold'
        Font.Style = []
        ParentFont = False
      end
    end
    object pnl_K2: TPanel
      Left = 101
      Top = 8
      Width = 88
      Height = 50
      BevelOuter = bvNone
      Color = $00332A22
      object lbl_LblReq: TLabel
        Left = 10
        Top = 7
        Width = 74
        Height = 13
        AutoSize = False
        Caption = 'REQUESTS'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $009E958A
        Font.Height = -10
        Font.Name = 'Bahnschrift'
        Font.Style = []
        ParentFont = False
      end
      object lbl_ValReq: TLabel
        Left = 10
        Top = 21
        Width = 74
        Height = 24
        AutoSize = False
        Caption = '0'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -19
        Font.Name = 'Bahnschrift SemiBold'
        Font.Style = []
        ParentFont = False
      end
    end
    object pnl_K3: TPanel
      Left = 190
      Top = 8
      Width = 88
      Height = 50
      BevelOuter = bvNone
      Color = $00332A22
      object lbl_LblMs: TLabel
        Left = 10
        Top = 7
        Width = 74
        Height = 13
        AutoSize = False
        Caption = 'BUSY TIME'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $009E958A
        Font.Height = -10
        Font.Name = 'Bahnschrift'
        Font.Style = []
        ParentFont = False
      end
      object lbl_ValMs: TLabel
        Left = 10
        Top = 21
        Width = 74
        Height = 24
        AutoSize = False
        Caption = '0s'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00EAE6E1
        Font.Height = -19
        Font.Name = 'Bahnschrift SemiBold'
        Font.Style = []
        ParentFont = False
      end
    end
    object pnl_K4: TPanel
      Left = 279
      Top = 8
      Width = 89
      Height = 50
      BevelOuter = bvNone
      Color = $00332A22
      OnDblClick = pnl_K4DblClick
      object lbl_LblStop: TLabel
        Left = 10
        Top = 7
        Width = 75
        Height = 13
        AutoSize = False
        Caption = 'AUTO-OFF IN'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $009E958A
        Font.Height = -10
        Font.Name = 'Bahnschrift'
        Font.Style = []
        ParentFont = False
        OnDblClick = pnl_K4DblClick
      end
      object lbl_ValStop: TLabel
        Left = 10
        Top = 21
        Width = 75
        Height = 24
        AutoSize = False
        Caption = '10m'
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $008AC062
        Font.Height = -19
        Font.Name = 'Bahnschrift SemiBold'
        Font.Style = []
        ParentFont = False
        OnDblClick = pnl_K4DblClick
      end
    end
  end
  object pnl_ErrBar: TPanel
    Left = 0
    Top = 116
    Width = 380
    Height = 0
    Align = alTop
    BevelOuter = bvNone
    Color = $0022243A
    object lbl_LastErr: TLabel
      Left = 12
      Top = 4
      Width = 356
      Height = 15
      AutoSize = False
      EllipsisPosition = epEndEllipsis
      Caption = ''
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00637AFF
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
    end
  end
  object pnl_Controls: TPanel
    Left = 0
    Top = 116
    Width = 380
    Height = 36
    Align = alTop
    BevelOuter = bvNone
    Color = $0027201A
    object pnl_Filter: TPanel
      Left = 12
      Top = 4
      Width = 176
      Height = 26
      BevelOuter = bvNone
      BorderWidth = 1
      Color = $004D4236
      TabOrder = 6
      object pnl_FilterIn: TPanel
        Left = 1
        Top = 1
        Width = 174
        Height = 24
        Align = alClient
        BevelOuter = bvNone
        Color = $001C1712
        TabOrder = 0
        object ico_Filter: TLabel
          Left = 7
          Top = 4
          Width = 16
          Height = 16
          AutoSize = False
          Caption = #59164
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $009E958A
          Font.Height = -12
          Font.Name = 'Segoe MDL2 Assets'
          Font.Style = []
          ParentFont = False
          Transparent = True
        end
        object edt_Filter: TEdit
          Left = 28
          Top = 5
          Width = 140
          Height = 16
          BorderStyle = bsNone
          Color = $001C1712
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 0
          Text = ''
          OnChange = edt_FilterChange
        end
      end
    end
    object chk_HidePings: TPanel
      Left = 192
      Top = 4
      Width = 56
      Height = 26
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'Hide pings'
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 7
      OnClick = chk_HidePingsClick
      OnMouseEnter = chk_HidePingsEnter
      OnMouseLeave = chk_HidePingsLeave
    end
    object chk_OnlySlow: TPanel
      Left = 252
      Top = 4
      Width = 56
      Height = 26
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'Slow only'
      Color = $0027201A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00C0B8AE
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 8
      OnClick = chk_OnlySlowClick
      OnMouseEnter = chk_OnlySlowEnter
      OnMouseLeave = chk_OnlySlowLeave
    end
    object chk_OnTop: TPanel
      Left = 312
      Top = 4
      Width = 56
      Height = 26
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'On top'
      Color = $003D332A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 9
      OnClick = chk_OnTopClick
      OnMouseEnter = chk_OnTopEnter
      OnMouseLeave = chk_OnTopLeave
    end
  end
  object pnl_TabBar: TPanel
    Left = 0
    Top = 152
    Width = 380
    Height = 32
    Align = alTop
    BevelOuter = bvNone
    Color = $0027201A
    object tab_Log: TPanel
      Left = 8
      Top = 0
      Width = 56
      Height = 30
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'Log'
      Color = $0027201A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00EAE6E1
      Font.Height = -11
      Font.Name = 'Segoe UI Semibold'
      Font.Style = []
      ParentFont = False
      TabOrder = 0
      OnClick = tab_LogClick
      OnMouseEnter = tab_LogEnter
      OnMouseLeave = tab_LogLeave
    end
    object tab_Perf: TPanel
      Left = 64
      Top = 0
      Width = 56
      Height = 30
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'Perf'
      Color = $0027201A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 1
      OnClick = tab_PerfClick
      OnMouseEnter = tab_PerfEnter
      OnMouseLeave = tab_PerfLeave
    end
    object tab_Config: TPanel
      Left = 120
      Top = 0
      Width = 56
      Height = 30
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'Config'
      Color = $0027201A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 3
      OnClick = tab_ConfigClick
      OnMouseEnter = tab_ConfigEnter
      OnMouseLeave = tab_ConfigLeave
    end
    object tab_Stats: TPanel
      Left = 176
      Top = 0
      Width = 56
      Height = 30
      BevelOuter = bvNone
      Alignment = taCenter
      Caption = 'Stats'
      Color = $0027201A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -11
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
      TabOrder = 4
      OnClick = tab_StatsClick
      OnMouseEnter = tab_StatsEnter
      OnMouseLeave = tab_StatsLeave
    end
    object lbl_LogHint: TLabel
      Left = 232
      Top = 9
      Width = 98
      Height = 14
      Alignment = taRightJustify
      AutoSize = False
      Caption = 'newest at top'
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -10
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
    end
    object btn_CopyLog: TPanel
      Left = 340
      Top = 4
      Width = 28
      Height = 22
      BevelOuter = bvNone
      Caption = #59592
      Color = $0027201A
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00C0B8AE
      Font.Height = -12
      Font.Name = 'Segoe MDL2 Assets'
      Font.Style = []
      ParentFont = False
      TabOrder = 2
      OnClick = btn_CopyLogClick
      OnMouseLeave = btn_CopyLogLeave
    end
    object pnl_TabRule: TPanel
      Left = 0
      Top = 31
      Width = 380
      Height = 1
      Align = alBottom
      BevelOuter = bvNone
      Color = $003B3229
      TabOrder = 5
    end
    object pnl_TabInk: TPanel
      Left = 18
      Top = 29
      Width = 36
      Height = 2
      BevelOuter = bvNone
      Color = $00FFA67E
      TabOrder = 6
    end
  end
  object pnl_Body: TPanel
    Left = 0
    Top = 184
    Width = 380
    Height = 410
    Align = alClient
    BevelOuter = bvNone
    BorderWidth = 8
    Color = $001C1712
    TabOrder = 3
    object pnl_Log: TPanel
      Left = 8
      Top = 8
      Width = 364
      Height = 394
      Align = alClient
      BevelOuter = bvNone
      Color = $001C1712
      TabOrder = 0
      object re_Log: TRichEdit
        Left = 0
        Top = 0
        Width = 364
        Height = 394
        Align = alClient
        BorderStyle = bsNone
        Color = $001C1712
        Font.Charset = DEFAULT_CHARSET
        Font.Color = $00D9D3CB
        Font.Height = -11
        Font.Name = 'Consolas'
        Font.Style = []
        HideSelection = True
        ParentFont = False
        PlainText = False
        ReadOnly = True
        ScrollBars = ssNone
        TabOrder = 0
        WordWrap = False
      end
    end
    object mmo_Perf: TMemo
      Left = 8
      Top = 8
      Width = 364
      Height = 330
      Align = alClient
      BorderStyle = bsNone
      Color = $001C1712
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00D9D3CB
      Font.Height = -11
      Font.Name = 'Consolas'
      Font.Style = []
      ParentFont = False
      ReadOnly = True
      ScrollBars = ssNone
      TabOrder = 1
      Visible = False
    end
    object mmo_Stats: TMemo
      Left = 8
      Top = 8
      Width = 364
      Height = 330
      Align = alClient
      BorderStyle = bsNone
      Color = $001C1712
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00D9D3CB
      Font.Height = -11
      Font.Name = 'Consolas'
      Font.Style = []
      ParentFont = False
      ReadOnly = True
      ScrollBars = ssNone
      TabOrder = 3
      Visible = False
    end
    object pnl_Config: TPanel
      Left = 0
      Top = 216
      Width = 380
      Height = 360
      Align = alClient
      BevelOuter = bvNone
      Color = $001C1712
      TabOrder = 4
      Visible = False
      object scr_Config: TScrollBox
        Left = 0
        Top = 0
        Width = 380
        Height = 360
        Align = alClient
        BorderStyle = bsNone
        Color = $001C1712
        ParentColor = False
        HorzScrollBar.Visible = False
        VertScrollBar.Tracking = True
        TabOrder = 0
        object lbl_CfgGrpPerm: TLabel
          Left = 4
          Top = 8
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'PERMISSIONS'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgEdits: TLabel
          Left = 4
          Top = 34
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Edits to designs'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_EditsAllowed: TPanel
          Left = 158
          Top = 30
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 1
          OnClick = opt_EditsAllowedClick
        end
        object opt_EditsReadOnly: TPanel
          Left = 254
          Top = 30
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Read-only'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 2
          OnClick = opt_EditsReadOnlyClick
        end
        object lbl_CfgEditsHint: TLabel
          Left = 4
          Top = 58
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg1: TPanel
          Left = 4
          Top = 94
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 3
        end
        object lbl_CfgDelete: TLabel
          Left = 4
          Top = 106
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Deleting'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_DeleteAllowed: TPanel
          Left = 158
          Top = 102
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 4
          OnClick = opt_DeleteAllowedClick
        end
        object opt_DeleteRefused: TPanel
          Left = 254
          Top = 102
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Refused'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 5
          OnClick = opt_DeleteRefusedClick
        end
        object lbl_CfgDeleteHint: TLabel
          Left = 4
          Top = 130
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg2: TPanel
          Left = 4
          Top = 166
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 6
        end
        object lbl_CfgClose: TLabel
          Left = 4
          Top = 178
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Closing documents'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_CloseAllowed: TPanel
          Left = 158
          Top = 174
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 7
          OnClick = opt_CloseAllowedClick
        end
        object opt_CloseRefused: TPanel
          Left = 254
          Top = 174
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Refused'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 8
          OnClick = opt_CloseRefusedClick
        end
        object lbl_CfgCloseHint: TLabel
          Left = 4
          Top = 202
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg3: TPanel
          Left = 4
          Top = 238
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 9
        end
        object lbl_CfgAuto: TLabel
          Left = 4
          Top = 250
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Menus, dialogs, keys'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_AutoOn: TPanel
          Left = 158
          Top = 246
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 10
          OnClick = opt_AutoOnClick
        end
        object opt_AutoOff: TPanel
          Left = 254
          Top = 246
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 11
          OnClick = opt_AutoOffClick
        end
        object lbl_CfgAutoHint: TLabel
          Left = 4
          Top = 274
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg4: TPanel
          Left = 4
          Top = 310
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 12
        end
        object lbl_CfgGrpView: TLabel
          Left = 4
          Top = 322
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'VIEW'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgView: TLabel
          Left = 4
          Top = 348
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Keep board in view'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ViewOff: TPanel
          Left = 158
          Top = 344
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 13
          OnClick = opt_ViewOffClick
        end
        object opt_ViewOn: TPanel
          Left = 254
          Top = 344
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 14
          OnClick = opt_ViewOnClick
        end
        object lbl_CfgViewHint: TLabel
          Left = 4
          Top = 372
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object lbl_CfgUnits: TLabel
          Left = 4
          Top = 412
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Lengths in'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_UnitsMil: TPanel
          Left = 158
          Top = 408
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'mil'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 40
          OnClick = opt_UnitsMilClick
        end
        object opt_UnitsMm: TPanel
          Left = 254
          Top = 408
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'mm'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 41
          OnClick = opt_UnitsMmClick
        end
        object lbl_CfgUnitsHint: TLabel
          Left = 4
          Top = 436
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg5: TPanel
          Left = 4
          Top = 472
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 15
        end
        object lbl_CfgGrpValues: TLabel
          Left = 4
          Top = 484
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'VALUES'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgValue: TLabel
          Left = 4
          Top = 506
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'Component value format'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_FmtNone: TPanel
          Left = 4
          Top = 526
          Width = 82
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'None'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 16
          OnClick = opt_FmtNoneClick
        end
        object opt_FmtRkm: TPanel
          Left = 90
          Top = 526
          Width = 82
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = '4K7  2u2'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 17
          OnClick = opt_FmtRkmClick
        end
        object opt_FmtSi: TPanel
          Left = 176
          Top = 526
          Width = 82
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = '4.7k  2.2u'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 18
          OnClick = opt_FmtSiClick
        end
        object opt_FmtSiUnit: TPanel
          Left = 262
          Top = 526
          Width = 82
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = '4.7k  2.2uF'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 19
          OnClick = opt_FmtSiUnitClick
        end
        object lbl_CfgValueHint: TLabel
          Left = 4
          Top = 554
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg6: TPanel
          Left = 4
          Top = 590
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 20
        end
        object lbl_CfgGrpEco: TLabel
          Left = 4
          Top = 602
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'DIALOGS'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgEco: TLabel
          Left = 4
          Top = 628
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Tool dialogs'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_EcoAuto: TPanel
          Left = 158
          Top = 624
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Automatic'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 21
          OnClick = opt_EcoAutoClick
        end
        object opt_EcoManual: TPanel
          Left = 254
          Top = 624
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Manual'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 22
          OnClick = opt_EcoManualClick
        end
        object lbl_CfgEcoHint: TLabel
          Left = 4
          Top = 652
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg7: TPanel
          Left = 4
          Top = 688
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 23
        end
        object lbl_CfgGrpChecks: TLabel
          Left = 4
          Top = 700
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'CHECKS'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgChkFp: TLabel
          Left = 4
          Top = 728
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Footprint vs drawing'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ChkFpOn: TPanel
          Left = 158
          Top = 724
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 24
          OnClick = opt_ChkFpOnClick
        end
        object opt_ChkFpOff: TPanel
          Left = 254
          Top = 724
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 25
          OnClick = opt_ChkFpOffClick
        end
        object lbl_CfgChkSym: TLabel
          Left = 4
          Top = 758
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Symbol vs pin table'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ChkSymOn: TPanel
          Left = 158
          Top = 754
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 26
          OnClick = opt_ChkSymOnClick
        end
        object opt_ChkSymOff: TPanel
          Left = 254
          Top = 754
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 27
          OnClick = opt_ChkSymOffClick
        end
        object lbl_CfgChkPad: TLabel
          Left = 4
          Top = 788
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Symbol pins vs pads'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ChkPadOn: TPanel
          Left = 158
          Top = 784
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 28
          OnClick = opt_ChkPadOnClick
        end
        object opt_ChkPadOff: TPanel
          Left = 254
          Top = 784
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 29
          OnClick = opt_ChkPadOffClick
        end
        object lbl_CfgChkBody: TLabel
          Left = 4
          Top = 818
          Width = 150
          Height = 16
          AutoSize = False
          Caption = '3D body vs drawing'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ChkBodyOn: TPanel
          Left = 158
          Top = 814
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 30
          OnClick = opt_ChkBodyOnClick
        end
        object opt_ChkBodyOff: TPanel
          Left = 254
          Top = 814
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 31
          OnClick = opt_ChkBodyOffClick
        end
        object lbl_CfgChkSpice: TLabel
          Left = 4
          Top = 848
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'SPICE model file'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ChkSpiceOn: TPanel
          Left = 158
          Top = 844
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 32
          OnClick = opt_ChkSpiceOnClick
        end
        object opt_ChkSpiceOff: TPanel
          Left = 254
          Top = 844
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 33
          OnClick = opt_ChkSpiceOffClick
        end
        object lbl_CfgChkFab: TLabel
          Left = 4
          Top = 878
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Fab export'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_ChkFabOn: TPanel
          Left = 158
          Top = 874
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 34
          OnClick = opt_ChkFabOnClick
        end
        object opt_ChkFabOff: TPanel
          Left = 254
          Top = 874
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 35
          OnClick = opt_ChkFabOffClick
        end
        object lbl_CfgChecksHint: TLabel
          Left = 4
          Top = 906
          Width = 340
          Height = 42
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg8: TPanel
          Left = 4
          Top = 956
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 23
        end
        object lbl_CfgGrpStats: TLabel
          Left = 4
          Top = 968
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'STATISTICS'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgStats: TLabel
          Left = 4
          Top = 994
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Token stats'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_StatsOn: TPanel
          Left = 158
          Top = 990
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'On'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 24
          OnClick = opt_StatsOnClick
        end
        object opt_StatsOff: TPanel
          Left = 254
          Top = 990
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 25
          OnClick = opt_StatsOffClick
        end
        object lbl_CfgStatsHint: TLabel
          Left = 4
          Top = 1018
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object sep_Cfg9: TPanel
          Left = 4
          Top = 1056
          Width = 340
          Height = 1
          BevelOuter = bvNone
          Color = $003D332A
          TabOrder = 60
        end
        object lbl_CfgGrpRoute: TLabel
          Left = 4
          Top = 1068
          Width = 340
          Height = 16
          AutoSize = False
          Caption = 'ROUTING AND 3D MODELS'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00FFA67E
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object lbl_CfgRouting: TLabel
          Left = 4
          Top = 1094
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Routing discipline'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_RouteEnforced: TPanel
          Left = 158
          Top = 1090
          Width = 60
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Enforced'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 61
          OnClick = opt_RouteEnforcedClick
        end
        object opt_RouteAdvisory: TPanel
          Left = 220
          Top = 1090
          Width = 62
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Advisory'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 62
          OnClick = opt_RouteAdvisoryClick
        end
        object opt_RouteOff: TPanel
          Left = 284
          Top = 1090
          Width = 60
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Off'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 63
          OnClick = opt_RouteOffClick
        end
        object lbl_CfgRoutingHint: TLabel
          Left = 4
          Top = 1118
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object lbl_CfgAutorouter: TLabel
          Left = 4
          Top = 1156
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Altium autorouter'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_AutorouterNotAllowed: TPanel
          Left = 158
          Top = 1152
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Not allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 64
          OnClick = opt_AutorouterNotAllowedClick
        end
        object opt_AutorouterAllowed: TPanel
          Left = 254
          Top = 1152
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 65
          OnClick = opt_AutorouterAllowedClick
        end
        object lbl_CfgAutorouterHint: TLabel
          Left = 4
          Top = 1180
          Width = 340
          Height = 28
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
        object lbl_CfgBasic3d: TLabel
          Left = 4
          Top = 1218
          Width = 150
          Height = 16
          AutoSize = False
          Caption = 'Basic 3D models'
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -12
          Font.Name = 'Segoe UI'
          Font.Style = [fsBold]
          ParentFont = False
        end
        object opt_Basic3dNotAllowed: TPanel
          Left = 158
          Top = 1214
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Not allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 66
          OnClick = opt_Basic3dNotAllowedClick
        end
        object opt_Basic3dAllowed: TPanel
          Left = 254
          Top = 1214
          Width = 90
          Height = 24
          BevelOuter = bvNone
          Alignment = taCenter
          Caption = 'Allowed'
          Color = $003D332A
          Cursor = crHandPoint
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00EAE6E1
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
          TabOrder = 67
          OnClick = opt_Basic3dAllowedClick
        end
        object lbl_CfgBasic3dHint: TLabel
          Left = 4
          Top = 1242
          Width = 340
          Height = 42
          AutoSize = False
          WordWrap = True
          Caption = ''
          Font.Charset = DEFAULT_CHARSET
          Font.Color = $00C0B8AE
          Font.Height = -11
          Font.Name = 'Segoe UI'
          Font.Style = []
          ParentFont = False
        end
      end
    end
  end
  object pnl_Footer: TPanel
    Left = 0
    Top = 594
    Width = 380
    Height = 26
    Align = alBottom
    BevelOuter = bvNone
    Color = $00130F0B
    object lbl_FooterHint: TLabel
      Left = 12
      Top = 6
      Width = 60
      Height = 14
      AutoSize = False
      Caption = 'Standalone:'
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $009E958A
      Font.Height = -10
      Font.Name = 'Segoe UI'
      Font.Style = []
      ParentFont = False
    end
    object lbl_LaunchCmd: TLabel
      Left = 72
      Top = 6
      Width = 264
      Height = 14
      AutoSize = False
      EllipsisPosition = epEndEllipsis
      Caption = 'python -m eda_agent.server dashboard --port 8766'
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00C0B8AE
      Font.Height = -10
      Font.Name = 'Consolas'
      Font.Style = []
      ParentFont = False
    end
    object btn_CopyCmd: TPanel
      Left = 340
      Top = 3
      Width = 28
      Height = 20
      BevelOuter = bvNone
      Caption = #59592
      Color = $00130F0B
      Cursor = crHandPoint
      Font.Charset = DEFAULT_CHARSET
      Font.Color = $00C0B8AE
      Font.Height = -12
      Font.Name = 'Segoe MDL2 Assets'
      Font.Style = []
      ParentFont = False
      TabOrder = 0
      OnClick = btn_CopyCmdClick
    end
  end
  object btn_Wake: TButton
    Left = -100
    Top = -100
    Width = 1
    Height = 1
    Caption = 'eda_wake'
    TabOrder = 99
    TabStop = False
    OnClick = btn_WakeClick
  end
  object tmr_Spinner: TTimer
    Enabled = False
    Interval = 120
    OnTimer = tmr_SpinnerTimer
    Left = 340
    Top = 8
  end
  object tmr_Poll: TTimer
    Enabled = False
    Interval = 10
    OnTimer = tmr_PollTimer
    Left = 308
    Top = 8
  end
end
