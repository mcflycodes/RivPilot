#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_2275487498210483135) {
   out_2275487498210483135[0] = delta_x[0] + nom_x[0];
   out_2275487498210483135[1] = delta_x[1] + nom_x[1];
   out_2275487498210483135[2] = delta_x[2] + nom_x[2];
   out_2275487498210483135[3] = delta_x[3] + nom_x[3];
   out_2275487498210483135[4] = delta_x[4] + nom_x[4];
   out_2275487498210483135[5] = delta_x[5] + nom_x[5];
   out_2275487498210483135[6] = delta_x[6] + nom_x[6];
   out_2275487498210483135[7] = delta_x[7] + nom_x[7];
   out_2275487498210483135[8] = delta_x[8] + nom_x[8];
   out_2275487498210483135[9] = delta_x[9] + nom_x[9];
   out_2275487498210483135[10] = delta_x[10] + nom_x[10];
   out_2275487498210483135[11] = delta_x[11] + nom_x[11];
   out_2275487498210483135[12] = delta_x[12] + nom_x[12];
   out_2275487498210483135[13] = delta_x[13] + nom_x[13];
   out_2275487498210483135[14] = delta_x[14] + nom_x[14];
   out_2275487498210483135[15] = delta_x[15] + nom_x[15];
   out_2275487498210483135[16] = delta_x[16] + nom_x[16];
   out_2275487498210483135[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_7285797199277700653) {
   out_7285797199277700653[0] = -nom_x[0] + true_x[0];
   out_7285797199277700653[1] = -nom_x[1] + true_x[1];
   out_7285797199277700653[2] = -nom_x[2] + true_x[2];
   out_7285797199277700653[3] = -nom_x[3] + true_x[3];
   out_7285797199277700653[4] = -nom_x[4] + true_x[4];
   out_7285797199277700653[5] = -nom_x[5] + true_x[5];
   out_7285797199277700653[6] = -nom_x[6] + true_x[6];
   out_7285797199277700653[7] = -nom_x[7] + true_x[7];
   out_7285797199277700653[8] = -nom_x[8] + true_x[8];
   out_7285797199277700653[9] = -nom_x[9] + true_x[9];
   out_7285797199277700653[10] = -nom_x[10] + true_x[10];
   out_7285797199277700653[11] = -nom_x[11] + true_x[11];
   out_7285797199277700653[12] = -nom_x[12] + true_x[12];
   out_7285797199277700653[13] = -nom_x[13] + true_x[13];
   out_7285797199277700653[14] = -nom_x[14] + true_x[14];
   out_7285797199277700653[15] = -nom_x[15] + true_x[15];
   out_7285797199277700653[16] = -nom_x[16] + true_x[16];
   out_7285797199277700653[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_5228933293453436095) {
   out_5228933293453436095[0] = 1.0;
   out_5228933293453436095[1] = 0.0;
   out_5228933293453436095[2] = 0.0;
   out_5228933293453436095[3] = 0.0;
   out_5228933293453436095[4] = 0.0;
   out_5228933293453436095[5] = 0.0;
   out_5228933293453436095[6] = 0.0;
   out_5228933293453436095[7] = 0.0;
   out_5228933293453436095[8] = 0.0;
   out_5228933293453436095[9] = 0.0;
   out_5228933293453436095[10] = 0.0;
   out_5228933293453436095[11] = 0.0;
   out_5228933293453436095[12] = 0.0;
   out_5228933293453436095[13] = 0.0;
   out_5228933293453436095[14] = 0.0;
   out_5228933293453436095[15] = 0.0;
   out_5228933293453436095[16] = 0.0;
   out_5228933293453436095[17] = 0.0;
   out_5228933293453436095[18] = 0.0;
   out_5228933293453436095[19] = 1.0;
   out_5228933293453436095[20] = 0.0;
   out_5228933293453436095[21] = 0.0;
   out_5228933293453436095[22] = 0.0;
   out_5228933293453436095[23] = 0.0;
   out_5228933293453436095[24] = 0.0;
   out_5228933293453436095[25] = 0.0;
   out_5228933293453436095[26] = 0.0;
   out_5228933293453436095[27] = 0.0;
   out_5228933293453436095[28] = 0.0;
   out_5228933293453436095[29] = 0.0;
   out_5228933293453436095[30] = 0.0;
   out_5228933293453436095[31] = 0.0;
   out_5228933293453436095[32] = 0.0;
   out_5228933293453436095[33] = 0.0;
   out_5228933293453436095[34] = 0.0;
   out_5228933293453436095[35] = 0.0;
   out_5228933293453436095[36] = 0.0;
   out_5228933293453436095[37] = 0.0;
   out_5228933293453436095[38] = 1.0;
   out_5228933293453436095[39] = 0.0;
   out_5228933293453436095[40] = 0.0;
   out_5228933293453436095[41] = 0.0;
   out_5228933293453436095[42] = 0.0;
   out_5228933293453436095[43] = 0.0;
   out_5228933293453436095[44] = 0.0;
   out_5228933293453436095[45] = 0.0;
   out_5228933293453436095[46] = 0.0;
   out_5228933293453436095[47] = 0.0;
   out_5228933293453436095[48] = 0.0;
   out_5228933293453436095[49] = 0.0;
   out_5228933293453436095[50] = 0.0;
   out_5228933293453436095[51] = 0.0;
   out_5228933293453436095[52] = 0.0;
   out_5228933293453436095[53] = 0.0;
   out_5228933293453436095[54] = 0.0;
   out_5228933293453436095[55] = 0.0;
   out_5228933293453436095[56] = 0.0;
   out_5228933293453436095[57] = 1.0;
   out_5228933293453436095[58] = 0.0;
   out_5228933293453436095[59] = 0.0;
   out_5228933293453436095[60] = 0.0;
   out_5228933293453436095[61] = 0.0;
   out_5228933293453436095[62] = 0.0;
   out_5228933293453436095[63] = 0.0;
   out_5228933293453436095[64] = 0.0;
   out_5228933293453436095[65] = 0.0;
   out_5228933293453436095[66] = 0.0;
   out_5228933293453436095[67] = 0.0;
   out_5228933293453436095[68] = 0.0;
   out_5228933293453436095[69] = 0.0;
   out_5228933293453436095[70] = 0.0;
   out_5228933293453436095[71] = 0.0;
   out_5228933293453436095[72] = 0.0;
   out_5228933293453436095[73] = 0.0;
   out_5228933293453436095[74] = 0.0;
   out_5228933293453436095[75] = 0.0;
   out_5228933293453436095[76] = 1.0;
   out_5228933293453436095[77] = 0.0;
   out_5228933293453436095[78] = 0.0;
   out_5228933293453436095[79] = 0.0;
   out_5228933293453436095[80] = 0.0;
   out_5228933293453436095[81] = 0.0;
   out_5228933293453436095[82] = 0.0;
   out_5228933293453436095[83] = 0.0;
   out_5228933293453436095[84] = 0.0;
   out_5228933293453436095[85] = 0.0;
   out_5228933293453436095[86] = 0.0;
   out_5228933293453436095[87] = 0.0;
   out_5228933293453436095[88] = 0.0;
   out_5228933293453436095[89] = 0.0;
   out_5228933293453436095[90] = 0.0;
   out_5228933293453436095[91] = 0.0;
   out_5228933293453436095[92] = 0.0;
   out_5228933293453436095[93] = 0.0;
   out_5228933293453436095[94] = 0.0;
   out_5228933293453436095[95] = 1.0;
   out_5228933293453436095[96] = 0.0;
   out_5228933293453436095[97] = 0.0;
   out_5228933293453436095[98] = 0.0;
   out_5228933293453436095[99] = 0.0;
   out_5228933293453436095[100] = 0.0;
   out_5228933293453436095[101] = 0.0;
   out_5228933293453436095[102] = 0.0;
   out_5228933293453436095[103] = 0.0;
   out_5228933293453436095[104] = 0.0;
   out_5228933293453436095[105] = 0.0;
   out_5228933293453436095[106] = 0.0;
   out_5228933293453436095[107] = 0.0;
   out_5228933293453436095[108] = 0.0;
   out_5228933293453436095[109] = 0.0;
   out_5228933293453436095[110] = 0.0;
   out_5228933293453436095[111] = 0.0;
   out_5228933293453436095[112] = 0.0;
   out_5228933293453436095[113] = 0.0;
   out_5228933293453436095[114] = 1.0;
   out_5228933293453436095[115] = 0.0;
   out_5228933293453436095[116] = 0.0;
   out_5228933293453436095[117] = 0.0;
   out_5228933293453436095[118] = 0.0;
   out_5228933293453436095[119] = 0.0;
   out_5228933293453436095[120] = 0.0;
   out_5228933293453436095[121] = 0.0;
   out_5228933293453436095[122] = 0.0;
   out_5228933293453436095[123] = 0.0;
   out_5228933293453436095[124] = 0.0;
   out_5228933293453436095[125] = 0.0;
   out_5228933293453436095[126] = 0.0;
   out_5228933293453436095[127] = 0.0;
   out_5228933293453436095[128] = 0.0;
   out_5228933293453436095[129] = 0.0;
   out_5228933293453436095[130] = 0.0;
   out_5228933293453436095[131] = 0.0;
   out_5228933293453436095[132] = 0.0;
   out_5228933293453436095[133] = 1.0;
   out_5228933293453436095[134] = 0.0;
   out_5228933293453436095[135] = 0.0;
   out_5228933293453436095[136] = 0.0;
   out_5228933293453436095[137] = 0.0;
   out_5228933293453436095[138] = 0.0;
   out_5228933293453436095[139] = 0.0;
   out_5228933293453436095[140] = 0.0;
   out_5228933293453436095[141] = 0.0;
   out_5228933293453436095[142] = 0.0;
   out_5228933293453436095[143] = 0.0;
   out_5228933293453436095[144] = 0.0;
   out_5228933293453436095[145] = 0.0;
   out_5228933293453436095[146] = 0.0;
   out_5228933293453436095[147] = 0.0;
   out_5228933293453436095[148] = 0.0;
   out_5228933293453436095[149] = 0.0;
   out_5228933293453436095[150] = 0.0;
   out_5228933293453436095[151] = 0.0;
   out_5228933293453436095[152] = 1.0;
   out_5228933293453436095[153] = 0.0;
   out_5228933293453436095[154] = 0.0;
   out_5228933293453436095[155] = 0.0;
   out_5228933293453436095[156] = 0.0;
   out_5228933293453436095[157] = 0.0;
   out_5228933293453436095[158] = 0.0;
   out_5228933293453436095[159] = 0.0;
   out_5228933293453436095[160] = 0.0;
   out_5228933293453436095[161] = 0.0;
   out_5228933293453436095[162] = 0.0;
   out_5228933293453436095[163] = 0.0;
   out_5228933293453436095[164] = 0.0;
   out_5228933293453436095[165] = 0.0;
   out_5228933293453436095[166] = 0.0;
   out_5228933293453436095[167] = 0.0;
   out_5228933293453436095[168] = 0.0;
   out_5228933293453436095[169] = 0.0;
   out_5228933293453436095[170] = 0.0;
   out_5228933293453436095[171] = 1.0;
   out_5228933293453436095[172] = 0.0;
   out_5228933293453436095[173] = 0.0;
   out_5228933293453436095[174] = 0.0;
   out_5228933293453436095[175] = 0.0;
   out_5228933293453436095[176] = 0.0;
   out_5228933293453436095[177] = 0.0;
   out_5228933293453436095[178] = 0.0;
   out_5228933293453436095[179] = 0.0;
   out_5228933293453436095[180] = 0.0;
   out_5228933293453436095[181] = 0.0;
   out_5228933293453436095[182] = 0.0;
   out_5228933293453436095[183] = 0.0;
   out_5228933293453436095[184] = 0.0;
   out_5228933293453436095[185] = 0.0;
   out_5228933293453436095[186] = 0.0;
   out_5228933293453436095[187] = 0.0;
   out_5228933293453436095[188] = 0.0;
   out_5228933293453436095[189] = 0.0;
   out_5228933293453436095[190] = 1.0;
   out_5228933293453436095[191] = 0.0;
   out_5228933293453436095[192] = 0.0;
   out_5228933293453436095[193] = 0.0;
   out_5228933293453436095[194] = 0.0;
   out_5228933293453436095[195] = 0.0;
   out_5228933293453436095[196] = 0.0;
   out_5228933293453436095[197] = 0.0;
   out_5228933293453436095[198] = 0.0;
   out_5228933293453436095[199] = 0.0;
   out_5228933293453436095[200] = 0.0;
   out_5228933293453436095[201] = 0.0;
   out_5228933293453436095[202] = 0.0;
   out_5228933293453436095[203] = 0.0;
   out_5228933293453436095[204] = 0.0;
   out_5228933293453436095[205] = 0.0;
   out_5228933293453436095[206] = 0.0;
   out_5228933293453436095[207] = 0.0;
   out_5228933293453436095[208] = 0.0;
   out_5228933293453436095[209] = 1.0;
   out_5228933293453436095[210] = 0.0;
   out_5228933293453436095[211] = 0.0;
   out_5228933293453436095[212] = 0.0;
   out_5228933293453436095[213] = 0.0;
   out_5228933293453436095[214] = 0.0;
   out_5228933293453436095[215] = 0.0;
   out_5228933293453436095[216] = 0.0;
   out_5228933293453436095[217] = 0.0;
   out_5228933293453436095[218] = 0.0;
   out_5228933293453436095[219] = 0.0;
   out_5228933293453436095[220] = 0.0;
   out_5228933293453436095[221] = 0.0;
   out_5228933293453436095[222] = 0.0;
   out_5228933293453436095[223] = 0.0;
   out_5228933293453436095[224] = 0.0;
   out_5228933293453436095[225] = 0.0;
   out_5228933293453436095[226] = 0.0;
   out_5228933293453436095[227] = 0.0;
   out_5228933293453436095[228] = 1.0;
   out_5228933293453436095[229] = 0.0;
   out_5228933293453436095[230] = 0.0;
   out_5228933293453436095[231] = 0.0;
   out_5228933293453436095[232] = 0.0;
   out_5228933293453436095[233] = 0.0;
   out_5228933293453436095[234] = 0.0;
   out_5228933293453436095[235] = 0.0;
   out_5228933293453436095[236] = 0.0;
   out_5228933293453436095[237] = 0.0;
   out_5228933293453436095[238] = 0.0;
   out_5228933293453436095[239] = 0.0;
   out_5228933293453436095[240] = 0.0;
   out_5228933293453436095[241] = 0.0;
   out_5228933293453436095[242] = 0.0;
   out_5228933293453436095[243] = 0.0;
   out_5228933293453436095[244] = 0.0;
   out_5228933293453436095[245] = 0.0;
   out_5228933293453436095[246] = 0.0;
   out_5228933293453436095[247] = 1.0;
   out_5228933293453436095[248] = 0.0;
   out_5228933293453436095[249] = 0.0;
   out_5228933293453436095[250] = 0.0;
   out_5228933293453436095[251] = 0.0;
   out_5228933293453436095[252] = 0.0;
   out_5228933293453436095[253] = 0.0;
   out_5228933293453436095[254] = 0.0;
   out_5228933293453436095[255] = 0.0;
   out_5228933293453436095[256] = 0.0;
   out_5228933293453436095[257] = 0.0;
   out_5228933293453436095[258] = 0.0;
   out_5228933293453436095[259] = 0.0;
   out_5228933293453436095[260] = 0.0;
   out_5228933293453436095[261] = 0.0;
   out_5228933293453436095[262] = 0.0;
   out_5228933293453436095[263] = 0.0;
   out_5228933293453436095[264] = 0.0;
   out_5228933293453436095[265] = 0.0;
   out_5228933293453436095[266] = 1.0;
   out_5228933293453436095[267] = 0.0;
   out_5228933293453436095[268] = 0.0;
   out_5228933293453436095[269] = 0.0;
   out_5228933293453436095[270] = 0.0;
   out_5228933293453436095[271] = 0.0;
   out_5228933293453436095[272] = 0.0;
   out_5228933293453436095[273] = 0.0;
   out_5228933293453436095[274] = 0.0;
   out_5228933293453436095[275] = 0.0;
   out_5228933293453436095[276] = 0.0;
   out_5228933293453436095[277] = 0.0;
   out_5228933293453436095[278] = 0.0;
   out_5228933293453436095[279] = 0.0;
   out_5228933293453436095[280] = 0.0;
   out_5228933293453436095[281] = 0.0;
   out_5228933293453436095[282] = 0.0;
   out_5228933293453436095[283] = 0.0;
   out_5228933293453436095[284] = 0.0;
   out_5228933293453436095[285] = 1.0;
   out_5228933293453436095[286] = 0.0;
   out_5228933293453436095[287] = 0.0;
   out_5228933293453436095[288] = 0.0;
   out_5228933293453436095[289] = 0.0;
   out_5228933293453436095[290] = 0.0;
   out_5228933293453436095[291] = 0.0;
   out_5228933293453436095[292] = 0.0;
   out_5228933293453436095[293] = 0.0;
   out_5228933293453436095[294] = 0.0;
   out_5228933293453436095[295] = 0.0;
   out_5228933293453436095[296] = 0.0;
   out_5228933293453436095[297] = 0.0;
   out_5228933293453436095[298] = 0.0;
   out_5228933293453436095[299] = 0.0;
   out_5228933293453436095[300] = 0.0;
   out_5228933293453436095[301] = 0.0;
   out_5228933293453436095[302] = 0.0;
   out_5228933293453436095[303] = 0.0;
   out_5228933293453436095[304] = 1.0;
   out_5228933293453436095[305] = 0.0;
   out_5228933293453436095[306] = 0.0;
   out_5228933293453436095[307] = 0.0;
   out_5228933293453436095[308] = 0.0;
   out_5228933293453436095[309] = 0.0;
   out_5228933293453436095[310] = 0.0;
   out_5228933293453436095[311] = 0.0;
   out_5228933293453436095[312] = 0.0;
   out_5228933293453436095[313] = 0.0;
   out_5228933293453436095[314] = 0.0;
   out_5228933293453436095[315] = 0.0;
   out_5228933293453436095[316] = 0.0;
   out_5228933293453436095[317] = 0.0;
   out_5228933293453436095[318] = 0.0;
   out_5228933293453436095[319] = 0.0;
   out_5228933293453436095[320] = 0.0;
   out_5228933293453436095[321] = 0.0;
   out_5228933293453436095[322] = 0.0;
   out_5228933293453436095[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_1034984534060143373) {
   out_1034984534060143373[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_1034984534060143373[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_1034984534060143373[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_1034984534060143373[3] = dt*state[12] + state[3];
   out_1034984534060143373[4] = dt*state[13] + state[4];
   out_1034984534060143373[5] = dt*state[14] + state[5];
   out_1034984534060143373[6] = state[6];
   out_1034984534060143373[7] = state[7];
   out_1034984534060143373[8] = state[8];
   out_1034984534060143373[9] = state[9];
   out_1034984534060143373[10] = state[10];
   out_1034984534060143373[11] = state[11];
   out_1034984534060143373[12] = state[12];
   out_1034984534060143373[13] = state[13];
   out_1034984534060143373[14] = state[14];
   out_1034984534060143373[15] = state[15];
   out_1034984534060143373[16] = state[16];
   out_1034984534060143373[17] = state[17];
}
void F_fun(double *state, double dt, double *out_1390193916833782155) {
   out_1390193916833782155[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1390193916833782155[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1390193916833782155[2] = 0;
   out_1390193916833782155[3] = 0;
   out_1390193916833782155[4] = 0;
   out_1390193916833782155[5] = 0;
   out_1390193916833782155[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1390193916833782155[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1390193916833782155[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1390193916833782155[9] = 0;
   out_1390193916833782155[10] = 0;
   out_1390193916833782155[11] = 0;
   out_1390193916833782155[12] = 0;
   out_1390193916833782155[13] = 0;
   out_1390193916833782155[14] = 0;
   out_1390193916833782155[15] = 0;
   out_1390193916833782155[16] = 0;
   out_1390193916833782155[17] = 0;
   out_1390193916833782155[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1390193916833782155[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1390193916833782155[20] = 0;
   out_1390193916833782155[21] = 0;
   out_1390193916833782155[22] = 0;
   out_1390193916833782155[23] = 0;
   out_1390193916833782155[24] = 0;
   out_1390193916833782155[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1390193916833782155[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1390193916833782155[27] = 0;
   out_1390193916833782155[28] = 0;
   out_1390193916833782155[29] = 0;
   out_1390193916833782155[30] = 0;
   out_1390193916833782155[31] = 0;
   out_1390193916833782155[32] = 0;
   out_1390193916833782155[33] = 0;
   out_1390193916833782155[34] = 0;
   out_1390193916833782155[35] = 0;
   out_1390193916833782155[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1390193916833782155[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1390193916833782155[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1390193916833782155[39] = 0;
   out_1390193916833782155[40] = 0;
   out_1390193916833782155[41] = 0;
   out_1390193916833782155[42] = 0;
   out_1390193916833782155[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1390193916833782155[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1390193916833782155[45] = 0;
   out_1390193916833782155[46] = 0;
   out_1390193916833782155[47] = 0;
   out_1390193916833782155[48] = 0;
   out_1390193916833782155[49] = 0;
   out_1390193916833782155[50] = 0;
   out_1390193916833782155[51] = 0;
   out_1390193916833782155[52] = 0;
   out_1390193916833782155[53] = 0;
   out_1390193916833782155[54] = 0;
   out_1390193916833782155[55] = 0;
   out_1390193916833782155[56] = 0;
   out_1390193916833782155[57] = 1;
   out_1390193916833782155[58] = 0;
   out_1390193916833782155[59] = 0;
   out_1390193916833782155[60] = 0;
   out_1390193916833782155[61] = 0;
   out_1390193916833782155[62] = 0;
   out_1390193916833782155[63] = 0;
   out_1390193916833782155[64] = 0;
   out_1390193916833782155[65] = 0;
   out_1390193916833782155[66] = dt;
   out_1390193916833782155[67] = 0;
   out_1390193916833782155[68] = 0;
   out_1390193916833782155[69] = 0;
   out_1390193916833782155[70] = 0;
   out_1390193916833782155[71] = 0;
   out_1390193916833782155[72] = 0;
   out_1390193916833782155[73] = 0;
   out_1390193916833782155[74] = 0;
   out_1390193916833782155[75] = 0;
   out_1390193916833782155[76] = 1;
   out_1390193916833782155[77] = 0;
   out_1390193916833782155[78] = 0;
   out_1390193916833782155[79] = 0;
   out_1390193916833782155[80] = 0;
   out_1390193916833782155[81] = 0;
   out_1390193916833782155[82] = 0;
   out_1390193916833782155[83] = 0;
   out_1390193916833782155[84] = 0;
   out_1390193916833782155[85] = dt;
   out_1390193916833782155[86] = 0;
   out_1390193916833782155[87] = 0;
   out_1390193916833782155[88] = 0;
   out_1390193916833782155[89] = 0;
   out_1390193916833782155[90] = 0;
   out_1390193916833782155[91] = 0;
   out_1390193916833782155[92] = 0;
   out_1390193916833782155[93] = 0;
   out_1390193916833782155[94] = 0;
   out_1390193916833782155[95] = 1;
   out_1390193916833782155[96] = 0;
   out_1390193916833782155[97] = 0;
   out_1390193916833782155[98] = 0;
   out_1390193916833782155[99] = 0;
   out_1390193916833782155[100] = 0;
   out_1390193916833782155[101] = 0;
   out_1390193916833782155[102] = 0;
   out_1390193916833782155[103] = 0;
   out_1390193916833782155[104] = dt;
   out_1390193916833782155[105] = 0;
   out_1390193916833782155[106] = 0;
   out_1390193916833782155[107] = 0;
   out_1390193916833782155[108] = 0;
   out_1390193916833782155[109] = 0;
   out_1390193916833782155[110] = 0;
   out_1390193916833782155[111] = 0;
   out_1390193916833782155[112] = 0;
   out_1390193916833782155[113] = 0;
   out_1390193916833782155[114] = 1;
   out_1390193916833782155[115] = 0;
   out_1390193916833782155[116] = 0;
   out_1390193916833782155[117] = 0;
   out_1390193916833782155[118] = 0;
   out_1390193916833782155[119] = 0;
   out_1390193916833782155[120] = 0;
   out_1390193916833782155[121] = 0;
   out_1390193916833782155[122] = 0;
   out_1390193916833782155[123] = 0;
   out_1390193916833782155[124] = 0;
   out_1390193916833782155[125] = 0;
   out_1390193916833782155[126] = 0;
   out_1390193916833782155[127] = 0;
   out_1390193916833782155[128] = 0;
   out_1390193916833782155[129] = 0;
   out_1390193916833782155[130] = 0;
   out_1390193916833782155[131] = 0;
   out_1390193916833782155[132] = 0;
   out_1390193916833782155[133] = 1;
   out_1390193916833782155[134] = 0;
   out_1390193916833782155[135] = 0;
   out_1390193916833782155[136] = 0;
   out_1390193916833782155[137] = 0;
   out_1390193916833782155[138] = 0;
   out_1390193916833782155[139] = 0;
   out_1390193916833782155[140] = 0;
   out_1390193916833782155[141] = 0;
   out_1390193916833782155[142] = 0;
   out_1390193916833782155[143] = 0;
   out_1390193916833782155[144] = 0;
   out_1390193916833782155[145] = 0;
   out_1390193916833782155[146] = 0;
   out_1390193916833782155[147] = 0;
   out_1390193916833782155[148] = 0;
   out_1390193916833782155[149] = 0;
   out_1390193916833782155[150] = 0;
   out_1390193916833782155[151] = 0;
   out_1390193916833782155[152] = 1;
   out_1390193916833782155[153] = 0;
   out_1390193916833782155[154] = 0;
   out_1390193916833782155[155] = 0;
   out_1390193916833782155[156] = 0;
   out_1390193916833782155[157] = 0;
   out_1390193916833782155[158] = 0;
   out_1390193916833782155[159] = 0;
   out_1390193916833782155[160] = 0;
   out_1390193916833782155[161] = 0;
   out_1390193916833782155[162] = 0;
   out_1390193916833782155[163] = 0;
   out_1390193916833782155[164] = 0;
   out_1390193916833782155[165] = 0;
   out_1390193916833782155[166] = 0;
   out_1390193916833782155[167] = 0;
   out_1390193916833782155[168] = 0;
   out_1390193916833782155[169] = 0;
   out_1390193916833782155[170] = 0;
   out_1390193916833782155[171] = 1;
   out_1390193916833782155[172] = 0;
   out_1390193916833782155[173] = 0;
   out_1390193916833782155[174] = 0;
   out_1390193916833782155[175] = 0;
   out_1390193916833782155[176] = 0;
   out_1390193916833782155[177] = 0;
   out_1390193916833782155[178] = 0;
   out_1390193916833782155[179] = 0;
   out_1390193916833782155[180] = 0;
   out_1390193916833782155[181] = 0;
   out_1390193916833782155[182] = 0;
   out_1390193916833782155[183] = 0;
   out_1390193916833782155[184] = 0;
   out_1390193916833782155[185] = 0;
   out_1390193916833782155[186] = 0;
   out_1390193916833782155[187] = 0;
   out_1390193916833782155[188] = 0;
   out_1390193916833782155[189] = 0;
   out_1390193916833782155[190] = 1;
   out_1390193916833782155[191] = 0;
   out_1390193916833782155[192] = 0;
   out_1390193916833782155[193] = 0;
   out_1390193916833782155[194] = 0;
   out_1390193916833782155[195] = 0;
   out_1390193916833782155[196] = 0;
   out_1390193916833782155[197] = 0;
   out_1390193916833782155[198] = 0;
   out_1390193916833782155[199] = 0;
   out_1390193916833782155[200] = 0;
   out_1390193916833782155[201] = 0;
   out_1390193916833782155[202] = 0;
   out_1390193916833782155[203] = 0;
   out_1390193916833782155[204] = 0;
   out_1390193916833782155[205] = 0;
   out_1390193916833782155[206] = 0;
   out_1390193916833782155[207] = 0;
   out_1390193916833782155[208] = 0;
   out_1390193916833782155[209] = 1;
   out_1390193916833782155[210] = 0;
   out_1390193916833782155[211] = 0;
   out_1390193916833782155[212] = 0;
   out_1390193916833782155[213] = 0;
   out_1390193916833782155[214] = 0;
   out_1390193916833782155[215] = 0;
   out_1390193916833782155[216] = 0;
   out_1390193916833782155[217] = 0;
   out_1390193916833782155[218] = 0;
   out_1390193916833782155[219] = 0;
   out_1390193916833782155[220] = 0;
   out_1390193916833782155[221] = 0;
   out_1390193916833782155[222] = 0;
   out_1390193916833782155[223] = 0;
   out_1390193916833782155[224] = 0;
   out_1390193916833782155[225] = 0;
   out_1390193916833782155[226] = 0;
   out_1390193916833782155[227] = 0;
   out_1390193916833782155[228] = 1;
   out_1390193916833782155[229] = 0;
   out_1390193916833782155[230] = 0;
   out_1390193916833782155[231] = 0;
   out_1390193916833782155[232] = 0;
   out_1390193916833782155[233] = 0;
   out_1390193916833782155[234] = 0;
   out_1390193916833782155[235] = 0;
   out_1390193916833782155[236] = 0;
   out_1390193916833782155[237] = 0;
   out_1390193916833782155[238] = 0;
   out_1390193916833782155[239] = 0;
   out_1390193916833782155[240] = 0;
   out_1390193916833782155[241] = 0;
   out_1390193916833782155[242] = 0;
   out_1390193916833782155[243] = 0;
   out_1390193916833782155[244] = 0;
   out_1390193916833782155[245] = 0;
   out_1390193916833782155[246] = 0;
   out_1390193916833782155[247] = 1;
   out_1390193916833782155[248] = 0;
   out_1390193916833782155[249] = 0;
   out_1390193916833782155[250] = 0;
   out_1390193916833782155[251] = 0;
   out_1390193916833782155[252] = 0;
   out_1390193916833782155[253] = 0;
   out_1390193916833782155[254] = 0;
   out_1390193916833782155[255] = 0;
   out_1390193916833782155[256] = 0;
   out_1390193916833782155[257] = 0;
   out_1390193916833782155[258] = 0;
   out_1390193916833782155[259] = 0;
   out_1390193916833782155[260] = 0;
   out_1390193916833782155[261] = 0;
   out_1390193916833782155[262] = 0;
   out_1390193916833782155[263] = 0;
   out_1390193916833782155[264] = 0;
   out_1390193916833782155[265] = 0;
   out_1390193916833782155[266] = 1;
   out_1390193916833782155[267] = 0;
   out_1390193916833782155[268] = 0;
   out_1390193916833782155[269] = 0;
   out_1390193916833782155[270] = 0;
   out_1390193916833782155[271] = 0;
   out_1390193916833782155[272] = 0;
   out_1390193916833782155[273] = 0;
   out_1390193916833782155[274] = 0;
   out_1390193916833782155[275] = 0;
   out_1390193916833782155[276] = 0;
   out_1390193916833782155[277] = 0;
   out_1390193916833782155[278] = 0;
   out_1390193916833782155[279] = 0;
   out_1390193916833782155[280] = 0;
   out_1390193916833782155[281] = 0;
   out_1390193916833782155[282] = 0;
   out_1390193916833782155[283] = 0;
   out_1390193916833782155[284] = 0;
   out_1390193916833782155[285] = 1;
   out_1390193916833782155[286] = 0;
   out_1390193916833782155[287] = 0;
   out_1390193916833782155[288] = 0;
   out_1390193916833782155[289] = 0;
   out_1390193916833782155[290] = 0;
   out_1390193916833782155[291] = 0;
   out_1390193916833782155[292] = 0;
   out_1390193916833782155[293] = 0;
   out_1390193916833782155[294] = 0;
   out_1390193916833782155[295] = 0;
   out_1390193916833782155[296] = 0;
   out_1390193916833782155[297] = 0;
   out_1390193916833782155[298] = 0;
   out_1390193916833782155[299] = 0;
   out_1390193916833782155[300] = 0;
   out_1390193916833782155[301] = 0;
   out_1390193916833782155[302] = 0;
   out_1390193916833782155[303] = 0;
   out_1390193916833782155[304] = 1;
   out_1390193916833782155[305] = 0;
   out_1390193916833782155[306] = 0;
   out_1390193916833782155[307] = 0;
   out_1390193916833782155[308] = 0;
   out_1390193916833782155[309] = 0;
   out_1390193916833782155[310] = 0;
   out_1390193916833782155[311] = 0;
   out_1390193916833782155[312] = 0;
   out_1390193916833782155[313] = 0;
   out_1390193916833782155[314] = 0;
   out_1390193916833782155[315] = 0;
   out_1390193916833782155[316] = 0;
   out_1390193916833782155[317] = 0;
   out_1390193916833782155[318] = 0;
   out_1390193916833782155[319] = 0;
   out_1390193916833782155[320] = 0;
   out_1390193916833782155[321] = 0;
   out_1390193916833782155[322] = 0;
   out_1390193916833782155[323] = 1;
}
void h_4(double *state, double *unused, double *out_8366690976064787400) {
   out_8366690976064787400[0] = state[6] + state[9];
   out_8366690976064787400[1] = state[7] + state[10];
   out_8366690976064787400[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_619148513298522626) {
   out_619148513298522626[0] = 0;
   out_619148513298522626[1] = 0;
   out_619148513298522626[2] = 0;
   out_619148513298522626[3] = 0;
   out_619148513298522626[4] = 0;
   out_619148513298522626[5] = 0;
   out_619148513298522626[6] = 1;
   out_619148513298522626[7] = 0;
   out_619148513298522626[8] = 0;
   out_619148513298522626[9] = 1;
   out_619148513298522626[10] = 0;
   out_619148513298522626[11] = 0;
   out_619148513298522626[12] = 0;
   out_619148513298522626[13] = 0;
   out_619148513298522626[14] = 0;
   out_619148513298522626[15] = 0;
   out_619148513298522626[16] = 0;
   out_619148513298522626[17] = 0;
   out_619148513298522626[18] = 0;
   out_619148513298522626[19] = 0;
   out_619148513298522626[20] = 0;
   out_619148513298522626[21] = 0;
   out_619148513298522626[22] = 0;
   out_619148513298522626[23] = 0;
   out_619148513298522626[24] = 0;
   out_619148513298522626[25] = 1;
   out_619148513298522626[26] = 0;
   out_619148513298522626[27] = 0;
   out_619148513298522626[28] = 1;
   out_619148513298522626[29] = 0;
   out_619148513298522626[30] = 0;
   out_619148513298522626[31] = 0;
   out_619148513298522626[32] = 0;
   out_619148513298522626[33] = 0;
   out_619148513298522626[34] = 0;
   out_619148513298522626[35] = 0;
   out_619148513298522626[36] = 0;
   out_619148513298522626[37] = 0;
   out_619148513298522626[38] = 0;
   out_619148513298522626[39] = 0;
   out_619148513298522626[40] = 0;
   out_619148513298522626[41] = 0;
   out_619148513298522626[42] = 0;
   out_619148513298522626[43] = 0;
   out_619148513298522626[44] = 1;
   out_619148513298522626[45] = 0;
   out_619148513298522626[46] = 0;
   out_619148513298522626[47] = 1;
   out_619148513298522626[48] = 0;
   out_619148513298522626[49] = 0;
   out_619148513298522626[50] = 0;
   out_619148513298522626[51] = 0;
   out_619148513298522626[52] = 0;
   out_619148513298522626[53] = 0;
}
void h_10(double *state, double *unused, double *out_2452905894084202643) {
   out_2452905894084202643[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_2452905894084202643[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_2452905894084202643[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_2997247964076746988) {
   out_2997247964076746988[0] = 0;
   out_2997247964076746988[1] = 9.8100000000000005*cos(state[1]);
   out_2997247964076746988[2] = 0;
   out_2997247964076746988[3] = 0;
   out_2997247964076746988[4] = -state[8];
   out_2997247964076746988[5] = state[7];
   out_2997247964076746988[6] = 0;
   out_2997247964076746988[7] = state[5];
   out_2997247964076746988[8] = -state[4];
   out_2997247964076746988[9] = 0;
   out_2997247964076746988[10] = 0;
   out_2997247964076746988[11] = 0;
   out_2997247964076746988[12] = 1;
   out_2997247964076746988[13] = 0;
   out_2997247964076746988[14] = 0;
   out_2997247964076746988[15] = 1;
   out_2997247964076746988[16] = 0;
   out_2997247964076746988[17] = 0;
   out_2997247964076746988[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_2997247964076746988[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_2997247964076746988[20] = 0;
   out_2997247964076746988[21] = state[8];
   out_2997247964076746988[22] = 0;
   out_2997247964076746988[23] = -state[6];
   out_2997247964076746988[24] = -state[5];
   out_2997247964076746988[25] = 0;
   out_2997247964076746988[26] = state[3];
   out_2997247964076746988[27] = 0;
   out_2997247964076746988[28] = 0;
   out_2997247964076746988[29] = 0;
   out_2997247964076746988[30] = 0;
   out_2997247964076746988[31] = 1;
   out_2997247964076746988[32] = 0;
   out_2997247964076746988[33] = 0;
   out_2997247964076746988[34] = 1;
   out_2997247964076746988[35] = 0;
   out_2997247964076746988[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_2997247964076746988[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_2997247964076746988[38] = 0;
   out_2997247964076746988[39] = -state[7];
   out_2997247964076746988[40] = state[6];
   out_2997247964076746988[41] = 0;
   out_2997247964076746988[42] = state[4];
   out_2997247964076746988[43] = -state[3];
   out_2997247964076746988[44] = 0;
   out_2997247964076746988[45] = 0;
   out_2997247964076746988[46] = 0;
   out_2997247964076746988[47] = 0;
   out_2997247964076746988[48] = 0;
   out_2997247964076746988[49] = 0;
   out_2997247964076746988[50] = 1;
   out_2997247964076746988[51] = 0;
   out_2997247964076746988[52] = 0;
   out_2997247964076746988[53] = 1;
}
void h_13(double *state, double *unused, double *out_8415674336697069916) {
   out_8415674336697069916[0] = state[3];
   out_8415674336697069916[1] = state[4];
   out_8415674336697069916[2] = state[5];
}
void H_13(double *state, double *unused, double *out_2593125312033810175) {
   out_2593125312033810175[0] = 0;
   out_2593125312033810175[1] = 0;
   out_2593125312033810175[2] = 0;
   out_2593125312033810175[3] = 1;
   out_2593125312033810175[4] = 0;
   out_2593125312033810175[5] = 0;
   out_2593125312033810175[6] = 0;
   out_2593125312033810175[7] = 0;
   out_2593125312033810175[8] = 0;
   out_2593125312033810175[9] = 0;
   out_2593125312033810175[10] = 0;
   out_2593125312033810175[11] = 0;
   out_2593125312033810175[12] = 0;
   out_2593125312033810175[13] = 0;
   out_2593125312033810175[14] = 0;
   out_2593125312033810175[15] = 0;
   out_2593125312033810175[16] = 0;
   out_2593125312033810175[17] = 0;
   out_2593125312033810175[18] = 0;
   out_2593125312033810175[19] = 0;
   out_2593125312033810175[20] = 0;
   out_2593125312033810175[21] = 0;
   out_2593125312033810175[22] = 1;
   out_2593125312033810175[23] = 0;
   out_2593125312033810175[24] = 0;
   out_2593125312033810175[25] = 0;
   out_2593125312033810175[26] = 0;
   out_2593125312033810175[27] = 0;
   out_2593125312033810175[28] = 0;
   out_2593125312033810175[29] = 0;
   out_2593125312033810175[30] = 0;
   out_2593125312033810175[31] = 0;
   out_2593125312033810175[32] = 0;
   out_2593125312033810175[33] = 0;
   out_2593125312033810175[34] = 0;
   out_2593125312033810175[35] = 0;
   out_2593125312033810175[36] = 0;
   out_2593125312033810175[37] = 0;
   out_2593125312033810175[38] = 0;
   out_2593125312033810175[39] = 0;
   out_2593125312033810175[40] = 0;
   out_2593125312033810175[41] = 1;
   out_2593125312033810175[42] = 0;
   out_2593125312033810175[43] = 0;
   out_2593125312033810175[44] = 0;
   out_2593125312033810175[45] = 0;
   out_2593125312033810175[46] = 0;
   out_2593125312033810175[47] = 0;
   out_2593125312033810175[48] = 0;
   out_2593125312033810175[49] = 0;
   out_2593125312033810175[50] = 0;
   out_2593125312033810175[51] = 0;
   out_2593125312033810175[52] = 0;
   out_2593125312033810175[53] = 0;
}
void h_14(double *state, double *unused, double *out_1413352740200881333) {
   out_1413352740200881333[0] = state[6];
   out_1413352740200881333[1] = state[7];
   out_1413352740200881333[2] = state[8];
}
void H_14(double *state, double *unused, double *out_3344092343040961903) {
   out_3344092343040961903[0] = 0;
   out_3344092343040961903[1] = 0;
   out_3344092343040961903[2] = 0;
   out_3344092343040961903[3] = 0;
   out_3344092343040961903[4] = 0;
   out_3344092343040961903[5] = 0;
   out_3344092343040961903[6] = 1;
   out_3344092343040961903[7] = 0;
   out_3344092343040961903[8] = 0;
   out_3344092343040961903[9] = 0;
   out_3344092343040961903[10] = 0;
   out_3344092343040961903[11] = 0;
   out_3344092343040961903[12] = 0;
   out_3344092343040961903[13] = 0;
   out_3344092343040961903[14] = 0;
   out_3344092343040961903[15] = 0;
   out_3344092343040961903[16] = 0;
   out_3344092343040961903[17] = 0;
   out_3344092343040961903[18] = 0;
   out_3344092343040961903[19] = 0;
   out_3344092343040961903[20] = 0;
   out_3344092343040961903[21] = 0;
   out_3344092343040961903[22] = 0;
   out_3344092343040961903[23] = 0;
   out_3344092343040961903[24] = 0;
   out_3344092343040961903[25] = 1;
   out_3344092343040961903[26] = 0;
   out_3344092343040961903[27] = 0;
   out_3344092343040961903[28] = 0;
   out_3344092343040961903[29] = 0;
   out_3344092343040961903[30] = 0;
   out_3344092343040961903[31] = 0;
   out_3344092343040961903[32] = 0;
   out_3344092343040961903[33] = 0;
   out_3344092343040961903[34] = 0;
   out_3344092343040961903[35] = 0;
   out_3344092343040961903[36] = 0;
   out_3344092343040961903[37] = 0;
   out_3344092343040961903[38] = 0;
   out_3344092343040961903[39] = 0;
   out_3344092343040961903[40] = 0;
   out_3344092343040961903[41] = 0;
   out_3344092343040961903[42] = 0;
   out_3344092343040961903[43] = 0;
   out_3344092343040961903[44] = 1;
   out_3344092343040961903[45] = 0;
   out_3344092343040961903[46] = 0;
   out_3344092343040961903[47] = 0;
   out_3344092343040961903[48] = 0;
   out_3344092343040961903[49] = 0;
   out_3344092343040961903[50] = 0;
   out_3344092343040961903[51] = 0;
   out_3344092343040961903[52] = 0;
   out_3344092343040961903[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_2275487498210483135) {
  err_fun(nom_x, delta_x, out_2275487498210483135);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_7285797199277700653) {
  inv_err_fun(nom_x, true_x, out_7285797199277700653);
}
void pose_H_mod_fun(double *state, double *out_5228933293453436095) {
  H_mod_fun(state, out_5228933293453436095);
}
void pose_f_fun(double *state, double dt, double *out_1034984534060143373) {
  f_fun(state,  dt, out_1034984534060143373);
}
void pose_F_fun(double *state, double dt, double *out_1390193916833782155) {
  F_fun(state,  dt, out_1390193916833782155);
}
void pose_h_4(double *state, double *unused, double *out_8366690976064787400) {
  h_4(state, unused, out_8366690976064787400);
}
void pose_H_4(double *state, double *unused, double *out_619148513298522626) {
  H_4(state, unused, out_619148513298522626);
}
void pose_h_10(double *state, double *unused, double *out_2452905894084202643) {
  h_10(state, unused, out_2452905894084202643);
}
void pose_H_10(double *state, double *unused, double *out_2997247964076746988) {
  H_10(state, unused, out_2997247964076746988);
}
void pose_h_13(double *state, double *unused, double *out_8415674336697069916) {
  h_13(state, unused, out_8415674336697069916);
}
void pose_H_13(double *state, double *unused, double *out_2593125312033810175) {
  H_13(state, unused, out_2593125312033810175);
}
void pose_h_14(double *state, double *unused, double *out_1413352740200881333) {
  h_14(state, unused, out_1413352740200881333);
}
void pose_H_14(double *state, double *unused, double *out_3344092343040961903) {
  H_14(state, unused, out_3344092343040961903);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
