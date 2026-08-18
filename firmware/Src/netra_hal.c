/**
 * @file  netra_hal.c
 * @brief Peripheral bring-up for the NETRA field controller.
 *
 * Every hardware touch point lives here so the application modules
 * (netra_audio.c, netra_lms.c, netra_gate.c, netra_modbus.c) stay testable
 * off-target — they call into this file through externs, and a host-side
 * test build substitutes a stub implementation.
 *
 * Register-level detail and the reasoning behind each setting is in
 * docs/10_Firmware_Guide.md §4.
 */

#include <stdbool.h>
#include <stdint.h>

#include "netra_audio.h"
#include "netra_config.h"
#include "netra_gate.h"
#include "netra_modbus.h"
#include "stm32l4xx_hal.h"

/* ── Handles ─────────────────────────────────────────────────────────── */

static DFSDM_Channel_HandleTypeDef hdfsdm_ch[MIC_COUNT];
static DFSDM_Filter_HandleTypeDef  hdfsdm_flt[MIC_COUNT];
static DMA_HandleTypeDef           hdma_dfsdm[MIC_COUNT];
static ADC_HandleTypeDef           hadc1;
static DMA_HandleTypeDef           hdma_adc1;
static TIM_HandleTypeDef           htim3;   /* lighting PWM */
static TIM_HandleTypeDef           htim6;   /* ADC trigger  */
static TIM_HandleTypeDef           htim7;   /* Modbus T3.5  */
static UART_HandleTypeDef          huart1;
static IWDG_HandleTypeDef          hiwdg;

static volatile bool adc_complete;

void netra_hal_error(const char *where);

/* ── Clocks ──────────────────────────────────────────────────────────── */

void netra_hal_clock_init(void)
{
    RCC_OscInitTypeDef osc = {0};
    RCC_ClkInitTypeDef clk = {0};

    /* Range 1 is mandatory above 26 MHz. Select it before raising SYSCLK. */
    if (HAL_PWREx_ControlVoltageScaling(PWR_REGULATOR_VOLTAGE_SCALE1) != HAL_OK) {
        netra_hal_error("vscale");
    }

    osc.OscillatorType      = RCC_OSCILLATORTYPE_HSE | RCC_OSCILLATORTYPE_LSI;
    osc.HSEState            = RCC_HSE_ON;
    osc.LSIState            = RCC_LSI_ON;          /* clocks the IWDG */
    osc.PLL.PLLState        = RCC_PLL_ON;
    osc.PLL.PLLSource       = RCC_PLLSOURCE_HSE;
    osc.PLL.PLLM            = NETRA_PLL_M;
    osc.PLL.PLLN            = NETRA_PLL_N;
    osc.PLL.PLLR            = NETRA_PLL_R;
    osc.PLL.PLLQ            = NETRA_PLL_Q;
    osc.PLL.PLLP            = RCC_PLLP_DIV7;

    if (HAL_RCC_OscConfig(&osc) != HAL_OK) {
        netra_hal_error("osc");
    }

    clk.ClockType      = RCC_CLOCKTYPE_SYSCLK | RCC_CLOCKTYPE_HCLK |
                         RCC_CLOCKTYPE_PCLK1  | RCC_CLOCKTYPE_PCLK2;
    clk.SYSCLKSource   = RCC_SYSCLKSOURCE_PLLCLK;
    clk.AHBCLKDivider  = RCC_SYSCLK_DIV1;
    clk.APB1CLKDivider = RCC_HCLK_DIV1;
    clk.APB2CLKDivider = RCC_HCLK_DIV1;

    /* 4 wait states at 80 MHz — RM0351 Table 11. HAL_RCC_ClockConfig raises
     * latency before the switch and lowers it after, in the right order. */
    if (HAL_RCC_ClockConfig(&clk, FLASH_LATENCY_4) != HAL_OK) {
        netra_hal_error("clk");
    }

    /* ART accelerator + prefetch. Without these we lose roughly a third of
     * the throughput to flash stalls, and the audio deadline gets tight. */
    __HAL_FLASH_INSTRUCTION_CACHE_ENABLE();
    __HAL_FLASH_DATA_CACHE_ENABLE();
    __HAL_FLASH_PREFETCH_BUFFER_ENABLE();

    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
    __HAL_RCC_DMA2_CLK_ENABLE();
}

/* ── GPIO ────────────────────────────────────────────────────────────── */

void netra_hal_gpio_init(void)
{
    GPIO_InitTypeDef gpio = {0};

    /* Outputs first, all driven low. The strike in particular must be
     * de-energised before its pin is configured as an output, or the pin's
     * reset state briefly unlocks the gate on every power-up. */
    HAL_GPIO_WritePin(GATE_STRIKE_GPIO_Port, GATE_STRIKE_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(RELAY4_GPIO_Port, RELAY4_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(LED_STATUS_GPIO_Port, LED_STATUS_Pin, GPIO_PIN_RESET);

    gpio.Mode  = GPIO_MODE_OUTPUT_PP;
    gpio.Pull  = GPIO_NOPULL;
    gpio.Speed = GPIO_SPEED_FREQ_LOW;

    gpio.Pin = GATE_STRIKE_Pin;  HAL_GPIO_Init(GATE_STRIKE_GPIO_Port, &gpio);
    gpio.Pin = RELAY4_Pin;       HAL_GPIO_Init(RELAY4_GPIO_Port, &gpio);
    gpio.Pin = LED_STATUS_Pin;   HAL_GPIO_Init(LED_STATUS_GPIO_Port, &gpio);

    /* DE must switch fast — a slow edge eats into the inter-frame gap. */
    gpio.Pin   = RS485_DE_Pin;
    gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    HAL_GPIO_Init(RS485_DE_GPIO_Port, &gpio);

    /* Inputs with pull-ups: all three are dry contacts to ground. */
    gpio.Mode  = GPIO_MODE_IT_RISING_FALLING;
    gpio.Pull  = GPIO_PULLUP;
    gpio.Speed = GPIO_SPEED_FREQ_LOW;

    gpio.Pin = GATE_CONTACT_Pin; HAL_GPIO_Init(GATE_CONTACT_GPIO_Port, &gpio);
    gpio.Pin = TAMPER_Pin;       HAL_GPIO_Init(TAMPER_GPIO_Port, &gpio);

    /* RTE only matters on press, not release. */
    gpio.Mode = GPIO_MODE_IT_FALLING;
    gpio.Pin  = GATE_RTE_Pin;
    HAL_GPIO_Init(GATE_RTE_GPIO_Port, &gpio);

    /* EXTI 10–15 share one vector; the ISR demultiplexes. */
    HAL_NVIC_SetPriority(EXTI15_10_IRQn, 6, 0);
    HAL_NVIC_EnableIRQ(EXTI15_10_IRQn);
}

void HAL_GPIO_EXTI_Callback(uint16_t pin)
{
    switch (pin) {
    case GATE_CONTACT_Pin: netra_gate_on_contact_irq(); break;
    case GATE_RTE_Pin:     netra_gate_on_rte_irq();     break;
    case TAMPER_Pin:       netra_gate_on_tamper_irq();  break;
    default: break;
    }
}

/* ── Timers ──────────────────────────────────────────────────────────── */

void netra_hal_timers_init(void)
{
    TIM_OC_InitTypeDef        oc   = {0};
    TIM_MasterConfigTypeDef   mst  = {0};
    GPIO_InitTypeDef          gpio = {0};

    /* TIM3 — 1 kHz lighting PWM on CH1..CH3. */
    __HAL_RCC_TIM3_CLK_ENABLE();

    htim3.Instance               = TIM3;
    htim3.Init.Prescaler         = RELAY_PWM_PRESCALER;
    htim3.Init.CounterMode       = TIM_COUNTERMODE_UP;
    htim3.Init.Period            = RELAY_PWM_PERIOD;
    htim3.Init.ClockDivision     = TIM_CLOCKDIVISION_DIV1;
    htim3.Init.AutoReloadPreload = TIM_AUTORELOAD_PRELOAD_ENABLE;

    if (HAL_TIM_PWM_Init(&htim3) != HAL_OK) {
        netra_hal_error("tim3");
    }

    oc.OCMode     = TIM_OCMODE_PWM1;
    oc.Pulse      = 0;
    oc.OCPolarity = TIM_OCPOLARITY_HIGH;
    oc.OCFastMode = TIM_OCFAST_DISABLE;

    for (uint32_t ch = TIM_CHANNEL_1; ch <= TIM_CHANNEL_3; ch += 4U) {
        if (HAL_TIM_PWM_ConfigChannel(&htim3, &oc, ch) != HAL_OK) {
            netra_hal_error("tim3_ch");
        }
        HAL_TIM_PWM_Start(&htim3, ch);
    }

    gpio.Mode      = GPIO_MODE_AF_PP;
    gpio.Pull      = GPIO_NOPULL;
    gpio.Speed     = GPIO_SPEED_FREQ_LOW;
    gpio.Alternate = GPIO_AF2_TIM3;
    gpio.Pin       = RELAY1_Pin | RELAY2_Pin;
    HAL_GPIO_Init(GPIOA, &gpio);
    gpio.Pin       = RELAY3_Pin;
    HAL_GPIO_Init(GPIOB, &gpio);

    /* TIM6 — 8 kHz ADC trigger via TRGO. */
    __HAL_RCC_TIM6_CLK_ENABLE();

    htim6.Instance           = TIM6;
    htim6.Init.Prescaler     = 9U;      /* 80 MHz / 10  = 8 MHz  */
    htim6.Init.CounterMode   = TIM_COUNTERMODE_UP;
    htim6.Init.Period        = 999U;    /*  8 MHz / 1000 = 8 kHz */

    if (HAL_TIM_Base_Init(&htim6) != HAL_OK) {
        netra_hal_error("tim6");
    }

    mst.MasterOutputTrigger = TIM_TRGO_UPDATE;
    mst.MasterSlaveMode     = TIM_MASTERSLAVEMODE_DISABLE;
    HAL_TIMEx_MasterConfigSynchronization(&htim6, &mst);
    HAL_TIM_Base_Start(&htim6);

    /* TIM7 — Modbus 3.5-character silence detector, one-shot per byte. */
    __HAL_RCC_TIM7_CLK_ENABLE();

    htim7.Instance        = TIM7;
    htim7.Init.Prescaler  = 79U;                 /* 1 MHz = 1 us/tick */
    htim7.Init.CounterMode = TIM_COUNTERMODE_UP;
    htim7.Init.Period     = MODBUS_T35_US - 1U;

    if (HAL_TIM_Base_Init(&htim7) != HAL_OK) {
        netra_hal_error("tim7");
    }
    __HAL_TIM_URS_ENABLE(&htim7);   /* only overflow raises the interrupt */

    HAL_NVIC_SetPriority(TIM7_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(TIM7_IRQn);
}

void TIM7_IRQHandler(void)
{
    if (__HAL_TIM_GET_FLAG(&htim7, TIM_FLAG_UPDATE)) {
        __HAL_TIM_CLEAR_FLAG(&htim7, TIM_FLAG_UPDATE);
        HAL_TIM_Base_Stop_IT(&htim7);
        netra_modbus_on_t35_expiry();
    }
}

/* ── UART / RS-485 ───────────────────────────────────────────────────── */

void netra_hal_uart_init(void)
{
    GPIO_InitTypeDef gpio = {0};

    __HAL_RCC_USART1_CLK_ENABLE();

    gpio.Pin       = GPIO_PIN_9 | GPIO_PIN_10;
    gpio.Mode      = GPIO_MODE_AF_PP;
    gpio.Pull      = GPIO_PULLUP;
    gpio.Speed     = GPIO_SPEED_FREQ_HIGH;
    gpio.Alternate = GPIO_AF7_USART1;
    HAL_GPIO_Init(GPIOA, &gpio);

    huart1.Instance          = USART1;
    huart1.Init.BaudRate     = RS485_BAUD;
    huart1.Init.WordLength   = UART_WORDLENGTH_8B;
    huart1.Init.StopBits     = UART_STOPBITS_1;
    huart1.Init.Parity       = UART_PARITY_NONE;
    huart1.Init.Mode         = UART_MODE_TX_RX;
    huart1.Init.HwFlowCtl    = UART_HWCONTROL_NONE;
    huart1.Init.OverSampling = UART_OVERSAMPLING_16;

    if (HAL_UART_Init(&huart1) != HAL_OK) {
        netra_hal_error("uart1");
    }

    HAL_NVIC_SetPriority(USART1_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(USART1_IRQn);
    __HAL_UART_ENABLE_IT(&huart1, UART_IT_RXNE);
}

void USART1_IRQHandler(void)
{
    if (__HAL_UART_GET_FLAG(&huart1, UART_FLAG_RXNE)) {
        const uint8_t byte = (uint8_t)(huart1.Instance->RDR & 0xFFU);
        netra_modbus_on_rx_byte(byte);

        /* Restart the silence timer on every byte: the frame ends when the
         * bus goes quiet, not at any byte count. */
        __HAL_TIM_SET_COUNTER(&htim7, 0);
        HAL_TIM_Base_Start_IT(&htim7);
        return;
    }

    /* A framing or overrun error leaves the peripheral stuck unless the
     * flags are cleared, and on a noisy RS-485 bus they will happen. */
    if (__HAL_UART_GET_FLAG(&huart1, UART_FLAG_ORE) ||
        __HAL_UART_GET_FLAG(&huart1, UART_FLAG_FE)  ||
        __HAL_UART_GET_FLAG(&huart1, UART_FLAG_NE)) {
        __HAL_UART_CLEAR_OREFLAG(&huart1);
        __HAL_UART_CLEAR_FEFLAG(&huart1);
        __HAL_UART_CLEAR_NEFLAG(&huart1);
    }
}

void netra_hal_rs485_send(const uint8_t *data, uint16_t length)
{
    HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_SET);

    HAL_UART_Transmit(&huart1, (uint8_t *)data, length, 100);

    /* Wait for TC, not TXE. TXE fires when the shift register accepts the
     * last byte, not when it has finished shifting it out — dropping DE on
     * TXE truncates the final byte and every reply fails CRC. */
    while (__HAL_UART_GET_FLAG(&huart1, UART_FLAG_TC) == RESET) {
    }

    HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_RESET);
}

/* ── ADC / metering ──────────────────────────────────────────────────── */

bool netra_hal_adc_start(uint16_t *buffer, uint32_t length)
{
    ADC_ChannelConfTypeDef ch   = {0};
    GPIO_InitTypeDef       gpio = {0};

    __HAL_RCC_ADC_CLK_ENABLE();

    gpio.Pin  = GPIO_PIN_0 | GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3 | GPIO_PIN_4;
    gpio.Mode = GPIO_MODE_ANALOG_ADC_CONTROL;
    gpio.Pull = GPIO_NOPULL;
    HAL_GPIO_Init(GPIOA, &gpio);

    hadc1.Instance                   = ADC1;
    hadc1.Init.ClockPrescaler        = ADC_CLOCK_SYNC_PCLK_DIV4;
    hadc1.Init.Resolution            = ADC_RESOLUTION_12B;
    hadc1.Init.DataAlign             = ADC_DATAALIGN_RIGHT;
    hadc1.Init.ScanConvMode          = ADC_SCAN_ENABLE;
    hadc1.Init.EOCSelection          = ADC_EOC_SEQ_CONV;
    hadc1.Init.ContinuousConvMode    = DISABLE;
    hadc1.Init.NbrOfConversion       = RELAY_COUNT + 1U;
    hadc1.Init.ExternalTrigConv      = ADC_EXTERNALTRIG_T6_TRGO;
    hadc1.Init.ExternalTrigConvEdge  = ADC_EXTERNALTRIGCONVEDGE_RISING;
    hadc1.Init.DMAContinuousRequests = ENABLE;
    hadc1.Init.Overrun               = ADC_OVR_DATA_OVERWRITTEN;

    /* 8x oversampling with a 3-bit shift gives ~13.5 effective bits, which
     * matters because the CT signal on a lightly loaded channel is small. */
    hadc1.Init.OversamplingMode              = ENABLE;
    hadc1.Init.Oversampling.Ratio            = ADC_OVERSAMPLING_RATIO_8;
    hadc1.Init.Oversampling.RightBitShift    = ADC_RIGHTBITSHIFT_3;
    hadc1.Init.Oversampling.TriggeredMode    = ADC_TRIGGEREDMODE_SINGLE_TRIGGER;
    hadc1.Init.Oversampling.OversamplingStopReset =
        ADC_REGOVERSAMPLING_CONTINUED_MODE;

    if (HAL_ADC_Init(&hadc1) != HAL_OK) {
        return false;
    }

    /* Mandatory after every reset. Skipping it costs 1–2 %, which is enough
     * to trip the lamp-fault threshold on a lightly loaded channel. */
    if (HAL_ADCEx_Calibration_Start(&hadc1, ADC_SINGLE_ENDED) != HAL_OK) {
        return false;
    }

    static const uint32_t channels[RELAY_COUNT + 1] = {
        ADC_CHANNEL_5, ADC_CHANNEL_6, ADC_CHANNEL_7,
        ADC_CHANNEL_8, ADC_CHANNEL_9,
    };
    static const uint32_t ranks[RELAY_COUNT + 1] = {
        ADC_REGULAR_RANK_1, ADC_REGULAR_RANK_2, ADC_REGULAR_RANK_3,
        ADC_REGULAR_RANK_4, ADC_REGULAR_RANK_5,
    };

    for (uint32_t i = 0; i < RELAY_COUNT + 1U; i++) {
        ch.Channel      = channels[i];
        ch.Rank         = ranks[i];
        /* Long sampling window: the CT burden presents a high source
         * impedance, and ES0290 §2.6 also requires well above 12.5 cycles
         * to avoid cross-channel sampling in scan mode. */
        ch.SamplingTime = ADC_SAMPLETIME_92CYCLES_5;
        ch.SingleDiff   = ADC_SINGLE_ENDED;
        ch.OffsetNumber = ADC_OFFSET_NONE;

        if (HAL_ADC_ConfigChannel(&hadc1, &ch) != HAL_OK) {
            return false;
        }
    }

    /* DMA1 channel 1 is hard-wired to ADC1 on this part. */
    hdma_adc1.Instance                 = DMA1_Channel1;
    hdma_adc1.Init.Request             = DMA_REQUEST_0;
    hdma_adc1.Init.Direction           = DMA_PERIPH_TO_MEMORY;
    hdma_adc1.Init.PeriphInc           = DMA_PINC_DISABLE;
    hdma_adc1.Init.MemInc              = DMA_MINC_ENABLE;
    hdma_adc1.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    hdma_adc1.Init.MemDataAlignment    = DMA_MDATAALIGN_HALFWORD;
    hdma_adc1.Init.Mode                = DMA_CIRCULAR;
    hdma_adc1.Init.Priority            = DMA_PRIORITY_MEDIUM;

    if (HAL_DMA_Init(&hdma_adc1) != HAL_OK) {
        return false;
    }
    __HAL_LINKDMA(&hadc1, DMA_Handle, hdma_adc1);

    HAL_NVIC_SetPriority(DMA1_Channel1_IRQn, 6, 0);
    HAL_NVIC_EnableIRQ(DMA1_Channel1_IRQn);

    return HAL_ADC_Start_DMA(&hadc1, (uint32_t *)buffer, length) == HAL_OK;
}

void DMA1_Channel1_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_adc1); }

void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc)
{
    if (hadc->Instance == ADC1) {
        adc_complete = true;
    }
}

bool netra_hal_adc_ready(void) { return adc_complete; }

/* ── DFSDM / microphones ─────────────────────────────────────────────── */

bool netra_hal_dfsdm_start(int32_t *buffers, uint32_t per_channel)
{
    GPIO_InitTypeDef gpio = {0};

    __HAL_RCC_DFSDM1_CLK_ENABLE();

    gpio.Mode      = GPIO_MODE_AF_PP;
    gpio.Pull      = GPIO_NOPULL;
    gpio.Speed     = GPIO_SPEED_FREQ_VERY_HIGH;
    gpio.Alternate = GPIO_AF6_DFSDM1;
    gpio.Pin       = GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_7;
    HAL_GPIO_Init(GPIOC, &gpio);

    /* Two microphones share each data line, sampled on opposite clock
     * edges — halves the pin count for a 4-mic array. */
    static const uint32_t data_pins[MIC_COUNT] = {
        DFSDM_CHANNEL_1, DFSDM_CHANNEL_1,
        DFSDM_CHANNEL_3, DFSDM_CHANNEL_3,
    };
    static const uint32_t edges[MIC_COUNT] = {
        DFSDM_CHANNEL_SPI_RISING,  DFSDM_CHANNEL_SPI_FALLING,
        DFSDM_CHANNEL_SPI_RISING,  DFSDM_CHANNEL_SPI_FALLING,
    };
    static DMA_Channel_TypeDef *const dma_channels[MIC_COUNT] = {
        DMA1_Channel4, DMA1_Channel5, DMA1_Channel6, DMA1_Channel7,
    };

    for (uint8_t m = 0; m < MIC_COUNT; m++) {
        hdfsdm_ch[m].Instance                    = DFSDM1_Channel0 + m;
        hdfsdm_ch[m].Init.OutputClock.Activation = ENABLE;
        hdfsdm_ch[m].Init.OutputClock.Selection  = DFSDM_CHANNEL_OUTPUT_CLOCK_AUDIO;
        /* 80 MHz / 39 ≈ 2.051 MHz PDM clock → /128 ≈ 16.02 kHz PCM. */
        hdfsdm_ch[m].Init.OutputClock.Divider    = 39;
        hdfsdm_ch[m].Init.Input.Multiplexer      = DFSDM_CHANNEL_EXTERNAL_INPUTS;
        hdfsdm_ch[m].Init.Input.DataPacking      = DFSDM_CHANNEL_STANDARD_MODE;
        hdfsdm_ch[m].Init.Input.Pins             = data_pins[m];
        hdfsdm_ch[m].Init.SerialInterface.Type   = edges[m];
        hdfsdm_ch[m].Init.SerialInterface.SpiClock =
            DFSDM_CHANNEL_SPI_CLOCK_INTERNAL;
        hdfsdm_ch[m].Init.Awd.FilterOrder        = DFSDM_CHANNEL_FASTSINC_ORDER;
        hdfsdm_ch[m].Init.Awd.Oversampling       = 10;
        hdfsdm_ch[m].Init.Offset                 = 0;
        hdfsdm_ch[m].Init.RightBitShift          = 0x02;

        if (HAL_DFSDM_ChannelInit(&hdfsdm_ch[m]) != HAL_OK) {
            return false;
        }

        hdfsdm_flt[m].Instance                          = DFSDM1_Filter0 + m;
        hdfsdm_flt[m].Init.RegularParam.Trigger         = DFSDM_FILTER_SW_TRIGGER;
        hdfsdm_flt[m].Init.RegularParam.FastMode        = ENABLE;
        hdfsdm_flt[m].Init.RegularParam.DmaMode         = ENABLE;
        /* Sinc³ gives ~60 dB rejection of the PDM shaping noise. Sinc² is
         * cheaper but leaves audible noise at 4–8 kHz, exactly where
         * glass-break energy sits. */
        hdfsdm_flt[m].Init.FilterParam.SincOrder        = DFSDM_FILTER_SINC3_ORDER;
        hdfsdm_flt[m].Init.FilterParam.Oversampling     = DFSDM_DECIMATION;
        hdfsdm_flt[m].Init.FilterParam.IntOversampling  = 1;

        if (HAL_DFSDM_FilterInit(&hdfsdm_flt[m]) != HAL_OK) {
            return false;
        }
        if (HAL_DFSDM_FilterConfigRegChannel(
                &hdfsdm_flt[m], data_pins[m],
                DFSDM_CONTINUOUS_CONV_ON) != HAL_OK) {
            return false;
        }

        hdma_dfsdm[m].Instance                 = dma_channels[m];
        hdma_dfsdm[m].Init.Request             = DMA_REQUEST_0;
        hdma_dfsdm[m].Init.Direction           = DMA_PERIPH_TO_MEMORY;
        hdma_dfsdm[m].Init.PeriphInc           = DMA_PINC_DISABLE;
        hdma_dfsdm[m].Init.MemInc              = DMA_MINC_ENABLE;
        hdma_dfsdm[m].Init.PeriphDataAlignment = DMA_PDATAALIGN_WORD;
        hdma_dfsdm[m].Init.MemDataAlignment    = DMA_MDATAALIGN_WORD;
        hdma_dfsdm[m].Init.Mode                = DMA_CIRCULAR;
        hdma_dfsdm[m].Init.Priority            = DMA_PRIORITY_HIGH;

        if (HAL_DMA_Init(&hdma_dfsdm[m]) != HAL_OK) {
            return false;
        }
        __HAL_LINKDMA(&hdfsdm_flt[m], hdmaReg, hdma_dfsdm[m]);
    }

    /* Only filter 0 drives the frame callbacks — all four DMAs run in
     * lockstep off the same clock, so one is enough to pace the pipeline. */
    HAL_NVIC_SetPriority(DMA1_Channel4_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(DMA1_Channel4_IRQn);

    for (uint8_t m = 0; m < MIC_COUNT; m++) {
        if (HAL_DFSDM_FilterRegularStart_DMA(
                &hdfsdm_flt[m], &buffers[m * per_channel],
                per_channel) != HAL_OK) {
            return false;
        }
    }
    return true;
}

void DMA1_Channel4_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_dfsdm[0]); }

void HAL_DFSDM_FilterRegConvHalfCpltCallback(DFSDM_Filter_HandleTypeDef *h)
{
    if (h->Instance == DFSDM1_Filter0) {
        netra_audio_on_half_complete();
    }
}

void HAL_DFSDM_FilterRegConvCpltCallback(DFSDM_Filter_HandleTypeDef *h)
{
    if (h->Instance == DFSDM1_Filter0) {
        netra_audio_on_full_complete();
    }
}

/* ── Watchdog ────────────────────────────────────────────────────────── */

void netra_hal_iwdg_init(void)
{
    hiwdg.Instance       = IWDG;
    hiwdg.Init.Prescaler = IWDG_PRESCALER_32;   /* 32 kHz / 32 = 1 kHz */
    hiwdg.Init.Window    = IWDG_WINDOW_DISABLE;
    hiwdg.Init.Reload    = IWDG_TIMEOUT_MS;     /* 4000 ticks = 4 s */

    if (HAL_IWDG_Init(&hiwdg) != HAL_OK) {
        netra_hal_error("iwdg");
    }
    /* IWDG cannot be stopped once started. That is what makes it worth
     * having — nothing in the application can disable it. */
}

void netra_hal_iwdg_refresh(void) { HAL_IWDG_Refresh(&hiwdg); }

/* ── Simple accessors ────────────────────────────────────────────────── */

void netra_hal_pwm_set(uint8_t channel, uint16_t compare)
{
    switch (channel) {
    case 1: __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_1, compare); break;
    case 2: __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_2, compare); break;
    case 3: __HAL_TIM_SET_COMPARE(&htim3, TIM_CHANNEL_3, compare); break;
    default: break;
    }
}

void netra_hal_relay_set(uint8_t channel, bool on)
{
    if (channel == 4U) {
        HAL_GPIO_WritePin(RELAY4_GPIO_Port, RELAY4_Pin,
                          on ? GPIO_PIN_SET : GPIO_PIN_RESET);
    }
}

void netra_hal_strike_set(bool energised)
{
    HAL_GPIO_WritePin(GATE_STRIKE_GPIO_Port, GATE_STRIKE_Pin,
                      energised ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

/* Both contacts are normally-closed to ground with a pull-up, so a LOW
 * reading means closed. */
bool netra_hal_contact_closed(void)
{
    return HAL_GPIO_ReadPin(GATE_CONTACT_GPIO_Port, GATE_CONTACT_Pin)
           == GPIO_PIN_RESET;
}

bool netra_hal_tamper_closed(void)
{
    return HAL_GPIO_ReadPin(TAMPER_GPIO_Port, TAMPER_Pin) == GPIO_PIN_RESET;
}

void netra_hal_led_set(bool on)
{
    HAL_GPIO_WritePin(LED_STATUS_GPIO_Port, LED_STATUS_Pin,
                      on ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

float netra_hal_mcu_temp_c(void)
{
    /* Factory calibration values live in system flash — see DS10198 §6.3.20.
     * The raw sensor reading is useless without them; they vary part to part. */
    const uint16_t cal30  = *(const uint16_t *)0x1FFF75A8U;   /* 30 C @ 3.0 V */
    const uint16_t cal130 = *(const uint16_t *)0x1FFF75CAU;   /* 130 C @ 3.0 V */

    if (cal130 == cal30) {
        return 0.0f;   /* uncalibrated part; don't divide by zero */
    }

    /* The internal channel isn't in our scan sequence, so this returns the
     * last cached conversion. Housekeeping refreshes it once a second. */
    extern volatile uint16_t netra_hal_temp_raw;
    const float scaled = (float)netra_hal_temp_raw * (3.3f / 3.0f);

    return ((130.0f - 30.0f) / (float)(cal130 - cal30)) *
           (scaled - (float)cal30) + 30.0f;
}

volatile uint16_t netra_hal_temp_raw;

/* ── Fault handler ───────────────────────────────────────────────────── */

void netra_hal_error(const char *where)
{
    (void)where;

    /* Non-fatal callers (audio init) continue; fatal ones spin here. Either
     * way the watchdog resets us if we never reach the scheduler, which is
     * the right outcome for a board nobody can reach. */
    __disable_irq();
    for (;;) {
        HAL_GPIO_TogglePin(LED_STATUS_GPIO_Port, LED_STATUS_Pin);
        for (volatile uint32_t i = 0; i < 400000U; i++) {
        }
    }
}
