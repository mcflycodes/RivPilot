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
void err_fun(double *nom_x, double *delta_x, double *out_6653224628849761286) {
   out_6653224628849761286[0] = delta_x[0] + nom_x[0];
   out_6653224628849761286[1] = delta_x[1] + nom_x[1];
   out_6653224628849761286[2] = delta_x[2] + nom_x[2];
   out_6653224628849761286[3] = delta_x[3] + nom_x[3];
   out_6653224628849761286[4] = delta_x[4] + nom_x[4];
   out_6653224628849761286[5] = delta_x[5] + nom_x[5];
   out_6653224628849761286[6] = delta_x[6] + nom_x[6];
   out_6653224628849761286[7] = delta_x[7] + nom_x[7];
   out_6653224628849761286[8] = delta_x[8] + nom_x[8];
   out_6653224628849761286[9] = delta_x[9] + nom_x[9];
   out_6653224628849761286[10] = delta_x[10] + nom_x[10];
   out_6653224628849761286[11] = delta_x[11] + nom_x[11];
   out_6653224628849761286[12] = delta_x[12] + nom_x[12];
   out_6653224628849761286[13] = delta_x[13] + nom_x[13];
   out_6653224628849761286[14] = delta_x[14] + nom_x[14];
   out_6653224628849761286[15] = delta_x[15] + nom_x[15];
   out_6653224628849761286[16] = delta_x[16] + nom_x[16];
   out_6653224628849761286[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_8098305749633627628) {
   out_8098305749633627628[0] = -nom_x[0] + true_x[0];
   out_8098305749633627628[1] = -nom_x[1] + true_x[1];
   out_8098305749633627628[2] = -nom_x[2] + true_x[2];
   out_8098305749633627628[3] = -nom_x[3] + true_x[3];
   out_8098305749633627628[4] = -nom_x[4] + true_x[4];
   out_8098305749633627628[5] = -nom_x[5] + true_x[5];
   out_8098305749633627628[6] = -nom_x[6] + true_x[6];
   out_8098305749633627628[7] = -nom_x[7] + true_x[7];
   out_8098305749633627628[8] = -nom_x[8] + true_x[8];
   out_8098305749633627628[9] = -nom_x[9] + true_x[9];
   out_8098305749633627628[10] = -nom_x[10] + true_x[10];
   out_8098305749633627628[11] = -nom_x[11] + true_x[11];
   out_8098305749633627628[12] = -nom_x[12] + true_x[12];
   out_8098305749633627628[13] = -nom_x[13] + true_x[13];
   out_8098305749633627628[14] = -nom_x[14] + true_x[14];
   out_8098305749633627628[15] = -nom_x[15] + true_x[15];
   out_8098305749633627628[16] = -nom_x[16] + true_x[16];
   out_8098305749633627628[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_7496129452622912797) {
   out_7496129452622912797[0] = 1.0;
   out_7496129452622912797[1] = 0.0;
   out_7496129452622912797[2] = 0.0;
   out_7496129452622912797[3] = 0.0;
   out_7496129452622912797[4] = 0.0;
   out_7496129452622912797[5] = 0.0;
   out_7496129452622912797[6] = 0.0;
   out_7496129452622912797[7] = 0.0;
   out_7496129452622912797[8] = 0.0;
   out_7496129452622912797[9] = 0.0;
   out_7496129452622912797[10] = 0.0;
   out_7496129452622912797[11] = 0.0;
   out_7496129452622912797[12] = 0.0;
   out_7496129452622912797[13] = 0.0;
   out_7496129452622912797[14] = 0.0;
   out_7496129452622912797[15] = 0.0;
   out_7496129452622912797[16] = 0.0;
   out_7496129452622912797[17] = 0.0;
   out_7496129452622912797[18] = 0.0;
   out_7496129452622912797[19] = 1.0;
   out_7496129452622912797[20] = 0.0;
   out_7496129452622912797[21] = 0.0;
   out_7496129452622912797[22] = 0.0;
   out_7496129452622912797[23] = 0.0;
   out_7496129452622912797[24] = 0.0;
   out_7496129452622912797[25] = 0.0;
   out_7496129452622912797[26] = 0.0;
   out_7496129452622912797[27] = 0.0;
   out_7496129452622912797[28] = 0.0;
   out_7496129452622912797[29] = 0.0;
   out_7496129452622912797[30] = 0.0;
   out_7496129452622912797[31] = 0.0;
   out_7496129452622912797[32] = 0.0;
   out_7496129452622912797[33] = 0.0;
   out_7496129452622912797[34] = 0.0;
   out_7496129452622912797[35] = 0.0;
   out_7496129452622912797[36] = 0.0;
   out_7496129452622912797[37] = 0.0;
   out_7496129452622912797[38] = 1.0;
   out_7496129452622912797[39] = 0.0;
   out_7496129452622912797[40] = 0.0;
   out_7496129452622912797[41] = 0.0;
   out_7496129452622912797[42] = 0.0;
   out_7496129452622912797[43] = 0.0;
   out_7496129452622912797[44] = 0.0;
   out_7496129452622912797[45] = 0.0;
   out_7496129452622912797[46] = 0.0;
   out_7496129452622912797[47] = 0.0;
   out_7496129452622912797[48] = 0.0;
   out_7496129452622912797[49] = 0.0;
   out_7496129452622912797[50] = 0.0;
   out_7496129452622912797[51] = 0.0;
   out_7496129452622912797[52] = 0.0;
   out_7496129452622912797[53] = 0.0;
   out_7496129452622912797[54] = 0.0;
   out_7496129452622912797[55] = 0.0;
   out_7496129452622912797[56] = 0.0;
   out_7496129452622912797[57] = 1.0;
   out_7496129452622912797[58] = 0.0;
   out_7496129452622912797[59] = 0.0;
   out_7496129452622912797[60] = 0.0;
   out_7496129452622912797[61] = 0.0;
   out_7496129452622912797[62] = 0.0;
   out_7496129452622912797[63] = 0.0;
   out_7496129452622912797[64] = 0.0;
   out_7496129452622912797[65] = 0.0;
   out_7496129452622912797[66] = 0.0;
   out_7496129452622912797[67] = 0.0;
   out_7496129452622912797[68] = 0.0;
   out_7496129452622912797[69] = 0.0;
   out_7496129452622912797[70] = 0.0;
   out_7496129452622912797[71] = 0.0;
   out_7496129452622912797[72] = 0.0;
   out_7496129452622912797[73] = 0.0;
   out_7496129452622912797[74] = 0.0;
   out_7496129452622912797[75] = 0.0;
   out_7496129452622912797[76] = 1.0;
   out_7496129452622912797[77] = 0.0;
   out_7496129452622912797[78] = 0.0;
   out_7496129452622912797[79] = 0.0;
   out_7496129452622912797[80] = 0.0;
   out_7496129452622912797[81] = 0.0;
   out_7496129452622912797[82] = 0.0;
   out_7496129452622912797[83] = 0.0;
   out_7496129452622912797[84] = 0.0;
   out_7496129452622912797[85] = 0.0;
   out_7496129452622912797[86] = 0.0;
   out_7496129452622912797[87] = 0.0;
   out_7496129452622912797[88] = 0.0;
   out_7496129452622912797[89] = 0.0;
   out_7496129452622912797[90] = 0.0;
   out_7496129452622912797[91] = 0.0;
   out_7496129452622912797[92] = 0.0;
   out_7496129452622912797[93] = 0.0;
   out_7496129452622912797[94] = 0.0;
   out_7496129452622912797[95] = 1.0;
   out_7496129452622912797[96] = 0.0;
   out_7496129452622912797[97] = 0.0;
   out_7496129452622912797[98] = 0.0;
   out_7496129452622912797[99] = 0.0;
   out_7496129452622912797[100] = 0.0;
   out_7496129452622912797[101] = 0.0;
   out_7496129452622912797[102] = 0.0;
   out_7496129452622912797[103] = 0.0;
   out_7496129452622912797[104] = 0.0;
   out_7496129452622912797[105] = 0.0;
   out_7496129452622912797[106] = 0.0;
   out_7496129452622912797[107] = 0.0;
   out_7496129452622912797[108] = 0.0;
   out_7496129452622912797[109] = 0.0;
   out_7496129452622912797[110] = 0.0;
   out_7496129452622912797[111] = 0.0;
   out_7496129452622912797[112] = 0.0;
   out_7496129452622912797[113] = 0.0;
   out_7496129452622912797[114] = 1.0;
   out_7496129452622912797[115] = 0.0;
   out_7496129452622912797[116] = 0.0;
   out_7496129452622912797[117] = 0.0;
   out_7496129452622912797[118] = 0.0;
   out_7496129452622912797[119] = 0.0;
   out_7496129452622912797[120] = 0.0;
   out_7496129452622912797[121] = 0.0;
   out_7496129452622912797[122] = 0.0;
   out_7496129452622912797[123] = 0.0;
   out_7496129452622912797[124] = 0.0;
   out_7496129452622912797[125] = 0.0;
   out_7496129452622912797[126] = 0.0;
   out_7496129452622912797[127] = 0.0;
   out_7496129452622912797[128] = 0.0;
   out_7496129452622912797[129] = 0.0;
   out_7496129452622912797[130] = 0.0;
   out_7496129452622912797[131] = 0.0;
   out_7496129452622912797[132] = 0.0;
   out_7496129452622912797[133] = 1.0;
   out_7496129452622912797[134] = 0.0;
   out_7496129452622912797[135] = 0.0;
   out_7496129452622912797[136] = 0.0;
   out_7496129452622912797[137] = 0.0;
   out_7496129452622912797[138] = 0.0;
   out_7496129452622912797[139] = 0.0;
   out_7496129452622912797[140] = 0.0;
   out_7496129452622912797[141] = 0.0;
   out_7496129452622912797[142] = 0.0;
   out_7496129452622912797[143] = 0.0;
   out_7496129452622912797[144] = 0.0;
   out_7496129452622912797[145] = 0.0;
   out_7496129452622912797[146] = 0.0;
   out_7496129452622912797[147] = 0.0;
   out_7496129452622912797[148] = 0.0;
   out_7496129452622912797[149] = 0.0;
   out_7496129452622912797[150] = 0.0;
   out_7496129452622912797[151] = 0.0;
   out_7496129452622912797[152] = 1.0;
   out_7496129452622912797[153] = 0.0;
   out_7496129452622912797[154] = 0.0;
   out_7496129452622912797[155] = 0.0;
   out_7496129452622912797[156] = 0.0;
   out_7496129452622912797[157] = 0.0;
   out_7496129452622912797[158] = 0.0;
   out_7496129452622912797[159] = 0.0;
   out_7496129452622912797[160] = 0.0;
   out_7496129452622912797[161] = 0.0;
   out_7496129452622912797[162] = 0.0;
   out_7496129452622912797[163] = 0.0;
   out_7496129452622912797[164] = 0.0;
   out_7496129452622912797[165] = 0.0;
   out_7496129452622912797[166] = 0.0;
   out_7496129452622912797[167] = 0.0;
   out_7496129452622912797[168] = 0.0;
   out_7496129452622912797[169] = 0.0;
   out_7496129452622912797[170] = 0.0;
   out_7496129452622912797[171] = 1.0;
   out_7496129452622912797[172] = 0.0;
   out_7496129452622912797[173] = 0.0;
   out_7496129452622912797[174] = 0.0;
   out_7496129452622912797[175] = 0.0;
   out_7496129452622912797[176] = 0.0;
   out_7496129452622912797[177] = 0.0;
   out_7496129452622912797[178] = 0.0;
   out_7496129452622912797[179] = 0.0;
   out_7496129452622912797[180] = 0.0;
   out_7496129452622912797[181] = 0.0;
   out_7496129452622912797[182] = 0.0;
   out_7496129452622912797[183] = 0.0;
   out_7496129452622912797[184] = 0.0;
   out_7496129452622912797[185] = 0.0;
   out_7496129452622912797[186] = 0.0;
   out_7496129452622912797[187] = 0.0;
   out_7496129452622912797[188] = 0.0;
   out_7496129452622912797[189] = 0.0;
   out_7496129452622912797[190] = 1.0;
   out_7496129452622912797[191] = 0.0;
   out_7496129452622912797[192] = 0.0;
   out_7496129452622912797[193] = 0.0;
   out_7496129452622912797[194] = 0.0;
   out_7496129452622912797[195] = 0.0;
   out_7496129452622912797[196] = 0.0;
   out_7496129452622912797[197] = 0.0;
   out_7496129452622912797[198] = 0.0;
   out_7496129452622912797[199] = 0.0;
   out_7496129452622912797[200] = 0.0;
   out_7496129452622912797[201] = 0.0;
   out_7496129452622912797[202] = 0.0;
   out_7496129452622912797[203] = 0.0;
   out_7496129452622912797[204] = 0.0;
   out_7496129452622912797[205] = 0.0;
   out_7496129452622912797[206] = 0.0;
   out_7496129452622912797[207] = 0.0;
   out_7496129452622912797[208] = 0.0;
   out_7496129452622912797[209] = 1.0;
   out_7496129452622912797[210] = 0.0;
   out_7496129452622912797[211] = 0.0;
   out_7496129452622912797[212] = 0.0;
   out_7496129452622912797[213] = 0.0;
   out_7496129452622912797[214] = 0.0;
   out_7496129452622912797[215] = 0.0;
   out_7496129452622912797[216] = 0.0;
   out_7496129452622912797[217] = 0.0;
   out_7496129452622912797[218] = 0.0;
   out_7496129452622912797[219] = 0.0;
   out_7496129452622912797[220] = 0.0;
   out_7496129452622912797[221] = 0.0;
   out_7496129452622912797[222] = 0.0;
   out_7496129452622912797[223] = 0.0;
   out_7496129452622912797[224] = 0.0;
   out_7496129452622912797[225] = 0.0;
   out_7496129452622912797[226] = 0.0;
   out_7496129452622912797[227] = 0.0;
   out_7496129452622912797[228] = 1.0;
   out_7496129452622912797[229] = 0.0;
   out_7496129452622912797[230] = 0.0;
   out_7496129452622912797[231] = 0.0;
   out_7496129452622912797[232] = 0.0;
   out_7496129452622912797[233] = 0.0;
   out_7496129452622912797[234] = 0.0;
   out_7496129452622912797[235] = 0.0;
   out_7496129452622912797[236] = 0.0;
   out_7496129452622912797[237] = 0.0;
   out_7496129452622912797[238] = 0.0;
   out_7496129452622912797[239] = 0.0;
   out_7496129452622912797[240] = 0.0;
   out_7496129452622912797[241] = 0.0;
   out_7496129452622912797[242] = 0.0;
   out_7496129452622912797[243] = 0.0;
   out_7496129452622912797[244] = 0.0;
   out_7496129452622912797[245] = 0.0;
   out_7496129452622912797[246] = 0.0;
   out_7496129452622912797[247] = 1.0;
   out_7496129452622912797[248] = 0.0;
   out_7496129452622912797[249] = 0.0;
   out_7496129452622912797[250] = 0.0;
   out_7496129452622912797[251] = 0.0;
   out_7496129452622912797[252] = 0.0;
   out_7496129452622912797[253] = 0.0;
   out_7496129452622912797[254] = 0.0;
   out_7496129452622912797[255] = 0.0;
   out_7496129452622912797[256] = 0.0;
   out_7496129452622912797[257] = 0.0;
   out_7496129452622912797[258] = 0.0;
   out_7496129452622912797[259] = 0.0;
   out_7496129452622912797[260] = 0.0;
   out_7496129452622912797[261] = 0.0;
   out_7496129452622912797[262] = 0.0;
   out_7496129452622912797[263] = 0.0;
   out_7496129452622912797[264] = 0.0;
   out_7496129452622912797[265] = 0.0;
   out_7496129452622912797[266] = 1.0;
   out_7496129452622912797[267] = 0.0;
   out_7496129452622912797[268] = 0.0;
   out_7496129452622912797[269] = 0.0;
   out_7496129452622912797[270] = 0.0;
   out_7496129452622912797[271] = 0.0;
   out_7496129452622912797[272] = 0.0;
   out_7496129452622912797[273] = 0.0;
   out_7496129452622912797[274] = 0.0;
   out_7496129452622912797[275] = 0.0;
   out_7496129452622912797[276] = 0.0;
   out_7496129452622912797[277] = 0.0;
   out_7496129452622912797[278] = 0.0;
   out_7496129452622912797[279] = 0.0;
   out_7496129452622912797[280] = 0.0;
   out_7496129452622912797[281] = 0.0;
   out_7496129452622912797[282] = 0.0;
   out_7496129452622912797[283] = 0.0;
   out_7496129452622912797[284] = 0.0;
   out_7496129452622912797[285] = 1.0;
   out_7496129452622912797[286] = 0.0;
   out_7496129452622912797[287] = 0.0;
   out_7496129452622912797[288] = 0.0;
   out_7496129452622912797[289] = 0.0;
   out_7496129452622912797[290] = 0.0;
   out_7496129452622912797[291] = 0.0;
   out_7496129452622912797[292] = 0.0;
   out_7496129452622912797[293] = 0.0;
   out_7496129452622912797[294] = 0.0;
   out_7496129452622912797[295] = 0.0;
   out_7496129452622912797[296] = 0.0;
   out_7496129452622912797[297] = 0.0;
   out_7496129452622912797[298] = 0.0;
   out_7496129452622912797[299] = 0.0;
   out_7496129452622912797[300] = 0.0;
   out_7496129452622912797[301] = 0.0;
   out_7496129452622912797[302] = 0.0;
   out_7496129452622912797[303] = 0.0;
   out_7496129452622912797[304] = 1.0;
   out_7496129452622912797[305] = 0.0;
   out_7496129452622912797[306] = 0.0;
   out_7496129452622912797[307] = 0.0;
   out_7496129452622912797[308] = 0.0;
   out_7496129452622912797[309] = 0.0;
   out_7496129452622912797[310] = 0.0;
   out_7496129452622912797[311] = 0.0;
   out_7496129452622912797[312] = 0.0;
   out_7496129452622912797[313] = 0.0;
   out_7496129452622912797[314] = 0.0;
   out_7496129452622912797[315] = 0.0;
   out_7496129452622912797[316] = 0.0;
   out_7496129452622912797[317] = 0.0;
   out_7496129452622912797[318] = 0.0;
   out_7496129452622912797[319] = 0.0;
   out_7496129452622912797[320] = 0.0;
   out_7496129452622912797[321] = 0.0;
   out_7496129452622912797[322] = 0.0;
   out_7496129452622912797[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_2298217623447014302) {
   out_2298217623447014302[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_2298217623447014302[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_2298217623447014302[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_2298217623447014302[3] = dt*state[12] + state[3];
   out_2298217623447014302[4] = dt*state[13] + state[4];
   out_2298217623447014302[5] = dt*state[14] + state[5];
   out_2298217623447014302[6] = state[6];
   out_2298217623447014302[7] = state[7];
   out_2298217623447014302[8] = state[8];
   out_2298217623447014302[9] = state[9];
   out_2298217623447014302[10] = state[10];
   out_2298217623447014302[11] = state[11];
   out_2298217623447014302[12] = state[12];
   out_2298217623447014302[13] = state[13];
   out_2298217623447014302[14] = state[14];
   out_2298217623447014302[15] = state[15];
   out_2298217623447014302[16] = state[16];
   out_2298217623447014302[17] = state[17];
}
void F_fun(double *state, double dt, double *out_1650013420833398839) {
   out_1650013420833398839[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1650013420833398839[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1650013420833398839[2] = 0;
   out_1650013420833398839[3] = 0;
   out_1650013420833398839[4] = 0;
   out_1650013420833398839[5] = 0;
   out_1650013420833398839[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1650013420833398839[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1650013420833398839[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1650013420833398839[9] = 0;
   out_1650013420833398839[10] = 0;
   out_1650013420833398839[11] = 0;
   out_1650013420833398839[12] = 0;
   out_1650013420833398839[13] = 0;
   out_1650013420833398839[14] = 0;
   out_1650013420833398839[15] = 0;
   out_1650013420833398839[16] = 0;
   out_1650013420833398839[17] = 0;
   out_1650013420833398839[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1650013420833398839[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1650013420833398839[20] = 0;
   out_1650013420833398839[21] = 0;
   out_1650013420833398839[22] = 0;
   out_1650013420833398839[23] = 0;
   out_1650013420833398839[24] = 0;
   out_1650013420833398839[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1650013420833398839[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1650013420833398839[27] = 0;
   out_1650013420833398839[28] = 0;
   out_1650013420833398839[29] = 0;
   out_1650013420833398839[30] = 0;
   out_1650013420833398839[31] = 0;
   out_1650013420833398839[32] = 0;
   out_1650013420833398839[33] = 0;
   out_1650013420833398839[34] = 0;
   out_1650013420833398839[35] = 0;
   out_1650013420833398839[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1650013420833398839[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1650013420833398839[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1650013420833398839[39] = 0;
   out_1650013420833398839[40] = 0;
   out_1650013420833398839[41] = 0;
   out_1650013420833398839[42] = 0;
   out_1650013420833398839[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1650013420833398839[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1650013420833398839[45] = 0;
   out_1650013420833398839[46] = 0;
   out_1650013420833398839[47] = 0;
   out_1650013420833398839[48] = 0;
   out_1650013420833398839[49] = 0;
   out_1650013420833398839[50] = 0;
   out_1650013420833398839[51] = 0;
   out_1650013420833398839[52] = 0;
   out_1650013420833398839[53] = 0;
   out_1650013420833398839[54] = 0;
   out_1650013420833398839[55] = 0;
   out_1650013420833398839[56] = 0;
   out_1650013420833398839[57] = 1;
   out_1650013420833398839[58] = 0;
   out_1650013420833398839[59] = 0;
   out_1650013420833398839[60] = 0;
   out_1650013420833398839[61] = 0;
   out_1650013420833398839[62] = 0;
   out_1650013420833398839[63] = 0;
   out_1650013420833398839[64] = 0;
   out_1650013420833398839[65] = 0;
   out_1650013420833398839[66] = dt;
   out_1650013420833398839[67] = 0;
   out_1650013420833398839[68] = 0;
   out_1650013420833398839[69] = 0;
   out_1650013420833398839[70] = 0;
   out_1650013420833398839[71] = 0;
   out_1650013420833398839[72] = 0;
   out_1650013420833398839[73] = 0;
   out_1650013420833398839[74] = 0;
   out_1650013420833398839[75] = 0;
   out_1650013420833398839[76] = 1;
   out_1650013420833398839[77] = 0;
   out_1650013420833398839[78] = 0;
   out_1650013420833398839[79] = 0;
   out_1650013420833398839[80] = 0;
   out_1650013420833398839[81] = 0;
   out_1650013420833398839[82] = 0;
   out_1650013420833398839[83] = 0;
   out_1650013420833398839[84] = 0;
   out_1650013420833398839[85] = dt;
   out_1650013420833398839[86] = 0;
   out_1650013420833398839[87] = 0;
   out_1650013420833398839[88] = 0;
   out_1650013420833398839[89] = 0;
   out_1650013420833398839[90] = 0;
   out_1650013420833398839[91] = 0;
   out_1650013420833398839[92] = 0;
   out_1650013420833398839[93] = 0;
   out_1650013420833398839[94] = 0;
   out_1650013420833398839[95] = 1;
   out_1650013420833398839[96] = 0;
   out_1650013420833398839[97] = 0;
   out_1650013420833398839[98] = 0;
   out_1650013420833398839[99] = 0;
   out_1650013420833398839[100] = 0;
   out_1650013420833398839[101] = 0;
   out_1650013420833398839[102] = 0;
   out_1650013420833398839[103] = 0;
   out_1650013420833398839[104] = dt;
   out_1650013420833398839[105] = 0;
   out_1650013420833398839[106] = 0;
   out_1650013420833398839[107] = 0;
   out_1650013420833398839[108] = 0;
   out_1650013420833398839[109] = 0;
   out_1650013420833398839[110] = 0;
   out_1650013420833398839[111] = 0;
   out_1650013420833398839[112] = 0;
   out_1650013420833398839[113] = 0;
   out_1650013420833398839[114] = 1;
   out_1650013420833398839[115] = 0;
   out_1650013420833398839[116] = 0;
   out_1650013420833398839[117] = 0;
   out_1650013420833398839[118] = 0;
   out_1650013420833398839[119] = 0;
   out_1650013420833398839[120] = 0;
   out_1650013420833398839[121] = 0;
   out_1650013420833398839[122] = 0;
   out_1650013420833398839[123] = 0;
   out_1650013420833398839[124] = 0;
   out_1650013420833398839[125] = 0;
   out_1650013420833398839[126] = 0;
   out_1650013420833398839[127] = 0;
   out_1650013420833398839[128] = 0;
   out_1650013420833398839[129] = 0;
   out_1650013420833398839[130] = 0;
   out_1650013420833398839[131] = 0;
   out_1650013420833398839[132] = 0;
   out_1650013420833398839[133] = 1;
   out_1650013420833398839[134] = 0;
   out_1650013420833398839[135] = 0;
   out_1650013420833398839[136] = 0;
   out_1650013420833398839[137] = 0;
   out_1650013420833398839[138] = 0;
   out_1650013420833398839[139] = 0;
   out_1650013420833398839[140] = 0;
   out_1650013420833398839[141] = 0;
   out_1650013420833398839[142] = 0;
   out_1650013420833398839[143] = 0;
   out_1650013420833398839[144] = 0;
   out_1650013420833398839[145] = 0;
   out_1650013420833398839[146] = 0;
   out_1650013420833398839[147] = 0;
   out_1650013420833398839[148] = 0;
   out_1650013420833398839[149] = 0;
   out_1650013420833398839[150] = 0;
   out_1650013420833398839[151] = 0;
   out_1650013420833398839[152] = 1;
   out_1650013420833398839[153] = 0;
   out_1650013420833398839[154] = 0;
   out_1650013420833398839[155] = 0;
   out_1650013420833398839[156] = 0;
   out_1650013420833398839[157] = 0;
   out_1650013420833398839[158] = 0;
   out_1650013420833398839[159] = 0;
   out_1650013420833398839[160] = 0;
   out_1650013420833398839[161] = 0;
   out_1650013420833398839[162] = 0;
   out_1650013420833398839[163] = 0;
   out_1650013420833398839[164] = 0;
   out_1650013420833398839[165] = 0;
   out_1650013420833398839[166] = 0;
   out_1650013420833398839[167] = 0;
   out_1650013420833398839[168] = 0;
   out_1650013420833398839[169] = 0;
   out_1650013420833398839[170] = 0;
   out_1650013420833398839[171] = 1;
   out_1650013420833398839[172] = 0;
   out_1650013420833398839[173] = 0;
   out_1650013420833398839[174] = 0;
   out_1650013420833398839[175] = 0;
   out_1650013420833398839[176] = 0;
   out_1650013420833398839[177] = 0;
   out_1650013420833398839[178] = 0;
   out_1650013420833398839[179] = 0;
   out_1650013420833398839[180] = 0;
   out_1650013420833398839[181] = 0;
   out_1650013420833398839[182] = 0;
   out_1650013420833398839[183] = 0;
   out_1650013420833398839[184] = 0;
   out_1650013420833398839[185] = 0;
   out_1650013420833398839[186] = 0;
   out_1650013420833398839[187] = 0;
   out_1650013420833398839[188] = 0;
   out_1650013420833398839[189] = 0;
   out_1650013420833398839[190] = 1;
   out_1650013420833398839[191] = 0;
   out_1650013420833398839[192] = 0;
   out_1650013420833398839[193] = 0;
   out_1650013420833398839[194] = 0;
   out_1650013420833398839[195] = 0;
   out_1650013420833398839[196] = 0;
   out_1650013420833398839[197] = 0;
   out_1650013420833398839[198] = 0;
   out_1650013420833398839[199] = 0;
   out_1650013420833398839[200] = 0;
   out_1650013420833398839[201] = 0;
   out_1650013420833398839[202] = 0;
   out_1650013420833398839[203] = 0;
   out_1650013420833398839[204] = 0;
   out_1650013420833398839[205] = 0;
   out_1650013420833398839[206] = 0;
   out_1650013420833398839[207] = 0;
   out_1650013420833398839[208] = 0;
   out_1650013420833398839[209] = 1;
   out_1650013420833398839[210] = 0;
   out_1650013420833398839[211] = 0;
   out_1650013420833398839[212] = 0;
   out_1650013420833398839[213] = 0;
   out_1650013420833398839[214] = 0;
   out_1650013420833398839[215] = 0;
   out_1650013420833398839[216] = 0;
   out_1650013420833398839[217] = 0;
   out_1650013420833398839[218] = 0;
   out_1650013420833398839[219] = 0;
   out_1650013420833398839[220] = 0;
   out_1650013420833398839[221] = 0;
   out_1650013420833398839[222] = 0;
   out_1650013420833398839[223] = 0;
   out_1650013420833398839[224] = 0;
   out_1650013420833398839[225] = 0;
   out_1650013420833398839[226] = 0;
   out_1650013420833398839[227] = 0;
   out_1650013420833398839[228] = 1;
   out_1650013420833398839[229] = 0;
   out_1650013420833398839[230] = 0;
   out_1650013420833398839[231] = 0;
   out_1650013420833398839[232] = 0;
   out_1650013420833398839[233] = 0;
   out_1650013420833398839[234] = 0;
   out_1650013420833398839[235] = 0;
   out_1650013420833398839[236] = 0;
   out_1650013420833398839[237] = 0;
   out_1650013420833398839[238] = 0;
   out_1650013420833398839[239] = 0;
   out_1650013420833398839[240] = 0;
   out_1650013420833398839[241] = 0;
   out_1650013420833398839[242] = 0;
   out_1650013420833398839[243] = 0;
   out_1650013420833398839[244] = 0;
   out_1650013420833398839[245] = 0;
   out_1650013420833398839[246] = 0;
   out_1650013420833398839[247] = 1;
   out_1650013420833398839[248] = 0;
   out_1650013420833398839[249] = 0;
   out_1650013420833398839[250] = 0;
   out_1650013420833398839[251] = 0;
   out_1650013420833398839[252] = 0;
   out_1650013420833398839[253] = 0;
   out_1650013420833398839[254] = 0;
   out_1650013420833398839[255] = 0;
   out_1650013420833398839[256] = 0;
   out_1650013420833398839[257] = 0;
   out_1650013420833398839[258] = 0;
   out_1650013420833398839[259] = 0;
   out_1650013420833398839[260] = 0;
   out_1650013420833398839[261] = 0;
   out_1650013420833398839[262] = 0;
   out_1650013420833398839[263] = 0;
   out_1650013420833398839[264] = 0;
   out_1650013420833398839[265] = 0;
   out_1650013420833398839[266] = 1;
   out_1650013420833398839[267] = 0;
   out_1650013420833398839[268] = 0;
   out_1650013420833398839[269] = 0;
   out_1650013420833398839[270] = 0;
   out_1650013420833398839[271] = 0;
   out_1650013420833398839[272] = 0;
   out_1650013420833398839[273] = 0;
   out_1650013420833398839[274] = 0;
   out_1650013420833398839[275] = 0;
   out_1650013420833398839[276] = 0;
   out_1650013420833398839[277] = 0;
   out_1650013420833398839[278] = 0;
   out_1650013420833398839[279] = 0;
   out_1650013420833398839[280] = 0;
   out_1650013420833398839[281] = 0;
   out_1650013420833398839[282] = 0;
   out_1650013420833398839[283] = 0;
   out_1650013420833398839[284] = 0;
   out_1650013420833398839[285] = 1;
   out_1650013420833398839[286] = 0;
   out_1650013420833398839[287] = 0;
   out_1650013420833398839[288] = 0;
   out_1650013420833398839[289] = 0;
   out_1650013420833398839[290] = 0;
   out_1650013420833398839[291] = 0;
   out_1650013420833398839[292] = 0;
   out_1650013420833398839[293] = 0;
   out_1650013420833398839[294] = 0;
   out_1650013420833398839[295] = 0;
   out_1650013420833398839[296] = 0;
   out_1650013420833398839[297] = 0;
   out_1650013420833398839[298] = 0;
   out_1650013420833398839[299] = 0;
   out_1650013420833398839[300] = 0;
   out_1650013420833398839[301] = 0;
   out_1650013420833398839[302] = 0;
   out_1650013420833398839[303] = 0;
   out_1650013420833398839[304] = 1;
   out_1650013420833398839[305] = 0;
   out_1650013420833398839[306] = 0;
   out_1650013420833398839[307] = 0;
   out_1650013420833398839[308] = 0;
   out_1650013420833398839[309] = 0;
   out_1650013420833398839[310] = 0;
   out_1650013420833398839[311] = 0;
   out_1650013420833398839[312] = 0;
   out_1650013420833398839[313] = 0;
   out_1650013420833398839[314] = 0;
   out_1650013420833398839[315] = 0;
   out_1650013420833398839[316] = 0;
   out_1650013420833398839[317] = 0;
   out_1650013420833398839[318] = 0;
   out_1650013420833398839[319] = 0;
   out_1650013420833398839[320] = 0;
   out_1650013420833398839[321] = 0;
   out_1650013420833398839[322] = 0;
   out_1650013420833398839[323] = 1;
}
void h_4(double *state, double *unused, double *out_6377460372542435176) {
   out_6377460372542435176[0] = state[6] + state[9];
   out_6377460372542435176[1] = state[7] + state[10];
   out_6377460372542435176[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_3645688591262337569) {
   out_3645688591262337569[0] = 0;
   out_3645688591262337569[1] = 0;
   out_3645688591262337569[2] = 0;
   out_3645688591262337569[3] = 0;
   out_3645688591262337569[4] = 0;
   out_3645688591262337569[5] = 0;
   out_3645688591262337569[6] = 1;
   out_3645688591262337569[7] = 0;
   out_3645688591262337569[8] = 0;
   out_3645688591262337569[9] = 1;
   out_3645688591262337569[10] = 0;
   out_3645688591262337569[11] = 0;
   out_3645688591262337569[12] = 0;
   out_3645688591262337569[13] = 0;
   out_3645688591262337569[14] = 0;
   out_3645688591262337569[15] = 0;
   out_3645688591262337569[16] = 0;
   out_3645688591262337569[17] = 0;
   out_3645688591262337569[18] = 0;
   out_3645688591262337569[19] = 0;
   out_3645688591262337569[20] = 0;
   out_3645688591262337569[21] = 0;
   out_3645688591262337569[22] = 0;
   out_3645688591262337569[23] = 0;
   out_3645688591262337569[24] = 0;
   out_3645688591262337569[25] = 1;
   out_3645688591262337569[26] = 0;
   out_3645688591262337569[27] = 0;
   out_3645688591262337569[28] = 1;
   out_3645688591262337569[29] = 0;
   out_3645688591262337569[30] = 0;
   out_3645688591262337569[31] = 0;
   out_3645688591262337569[32] = 0;
   out_3645688591262337569[33] = 0;
   out_3645688591262337569[34] = 0;
   out_3645688591262337569[35] = 0;
   out_3645688591262337569[36] = 0;
   out_3645688591262337569[37] = 0;
   out_3645688591262337569[38] = 0;
   out_3645688591262337569[39] = 0;
   out_3645688591262337569[40] = 0;
   out_3645688591262337569[41] = 0;
   out_3645688591262337569[42] = 0;
   out_3645688591262337569[43] = 0;
   out_3645688591262337569[44] = 1;
   out_3645688591262337569[45] = 0;
   out_3645688591262337569[46] = 0;
   out_3645688591262337569[47] = 1;
   out_3645688591262337569[48] = 0;
   out_3645688591262337569[49] = 0;
   out_3645688591262337569[50] = 0;
   out_3645688591262337569[51] = 0;
   out_3645688591262337569[52] = 0;
   out_3645688591262337569[53] = 0;
}
void h_10(double *state, double *unused, double *out_5395510237285978927) {
   out_5395510237285978927[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_5395510237285978927[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_5395510237285978927[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_7347212878757296808) {
   out_7347212878757296808[0] = 0;
   out_7347212878757296808[1] = 9.8100000000000005*cos(state[1]);
   out_7347212878757296808[2] = 0;
   out_7347212878757296808[3] = 0;
   out_7347212878757296808[4] = -state[8];
   out_7347212878757296808[5] = state[7];
   out_7347212878757296808[6] = 0;
   out_7347212878757296808[7] = state[5];
   out_7347212878757296808[8] = -state[4];
   out_7347212878757296808[9] = 0;
   out_7347212878757296808[10] = 0;
   out_7347212878757296808[11] = 0;
   out_7347212878757296808[12] = 1;
   out_7347212878757296808[13] = 0;
   out_7347212878757296808[14] = 0;
   out_7347212878757296808[15] = 1;
   out_7347212878757296808[16] = 0;
   out_7347212878757296808[17] = 0;
   out_7347212878757296808[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_7347212878757296808[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_7347212878757296808[20] = 0;
   out_7347212878757296808[21] = state[8];
   out_7347212878757296808[22] = 0;
   out_7347212878757296808[23] = -state[6];
   out_7347212878757296808[24] = -state[5];
   out_7347212878757296808[25] = 0;
   out_7347212878757296808[26] = state[3];
   out_7347212878757296808[27] = 0;
   out_7347212878757296808[28] = 0;
   out_7347212878757296808[29] = 0;
   out_7347212878757296808[30] = 0;
   out_7347212878757296808[31] = 1;
   out_7347212878757296808[32] = 0;
   out_7347212878757296808[33] = 0;
   out_7347212878757296808[34] = 1;
   out_7347212878757296808[35] = 0;
   out_7347212878757296808[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_7347212878757296808[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_7347212878757296808[38] = 0;
   out_7347212878757296808[39] = -state[7];
   out_7347212878757296808[40] = state[6];
   out_7347212878757296808[41] = 0;
   out_7347212878757296808[42] = state[4];
   out_7347212878757296808[43] = -state[3];
   out_7347212878757296808[44] = 0;
   out_7347212878757296808[45] = 0;
   out_7347212878757296808[46] = 0;
   out_7347212878757296808[47] = 0;
   out_7347212878757296808[48] = 0;
   out_7347212878757296808[49] = 0;
   out_7347212878757296808[50] = 1;
   out_7347212878757296808[51] = 0;
   out_7347212878757296808[52] = 0;
   out_7347212878757296808[53] = 1;
}
void h_13(double *state, double *unused, double *out_3024673064860977580) {
   out_3024673064860977580[0] = state[3];
   out_3024673064860977580[1] = state[4];
   out_3024673064860977580[2] = state[5];
}
void H_13(double *state, double *unused, double *out_433414765930004768) {
   out_433414765930004768[0] = 0;
   out_433414765930004768[1] = 0;
   out_433414765930004768[2] = 0;
   out_433414765930004768[3] = 1;
   out_433414765930004768[4] = 0;
   out_433414765930004768[5] = 0;
   out_433414765930004768[6] = 0;
   out_433414765930004768[7] = 0;
   out_433414765930004768[8] = 0;
   out_433414765930004768[9] = 0;
   out_433414765930004768[10] = 0;
   out_433414765930004768[11] = 0;
   out_433414765930004768[12] = 0;
   out_433414765930004768[13] = 0;
   out_433414765930004768[14] = 0;
   out_433414765930004768[15] = 0;
   out_433414765930004768[16] = 0;
   out_433414765930004768[17] = 0;
   out_433414765930004768[18] = 0;
   out_433414765930004768[19] = 0;
   out_433414765930004768[20] = 0;
   out_433414765930004768[21] = 0;
   out_433414765930004768[22] = 1;
   out_433414765930004768[23] = 0;
   out_433414765930004768[24] = 0;
   out_433414765930004768[25] = 0;
   out_433414765930004768[26] = 0;
   out_433414765930004768[27] = 0;
   out_433414765930004768[28] = 0;
   out_433414765930004768[29] = 0;
   out_433414765930004768[30] = 0;
   out_433414765930004768[31] = 0;
   out_433414765930004768[32] = 0;
   out_433414765930004768[33] = 0;
   out_433414765930004768[34] = 0;
   out_433414765930004768[35] = 0;
   out_433414765930004768[36] = 0;
   out_433414765930004768[37] = 0;
   out_433414765930004768[38] = 0;
   out_433414765930004768[39] = 0;
   out_433414765930004768[40] = 0;
   out_433414765930004768[41] = 1;
   out_433414765930004768[42] = 0;
   out_433414765930004768[43] = 0;
   out_433414765930004768[44] = 0;
   out_433414765930004768[45] = 0;
   out_433414765930004768[46] = 0;
   out_433414765930004768[47] = 0;
   out_433414765930004768[48] = 0;
   out_433414765930004768[49] = 0;
   out_433414765930004768[50] = 0;
   out_433414765930004768[51] = 0;
   out_433414765930004768[52] = 0;
   out_433414765930004768[53] = 0;
}
void h_14(double *state, double *unused, double *out_341946387159583312) {
   out_341946387159583312[0] = state[6];
   out_341946387159583312[1] = state[7];
   out_341946387159583312[2] = state[8];
}
void H_14(double *state, double *unused, double *out_317552265077146960) {
   out_317552265077146960[0] = 0;
   out_317552265077146960[1] = 0;
   out_317552265077146960[2] = 0;
   out_317552265077146960[3] = 0;
   out_317552265077146960[4] = 0;
   out_317552265077146960[5] = 0;
   out_317552265077146960[6] = 1;
   out_317552265077146960[7] = 0;
   out_317552265077146960[8] = 0;
   out_317552265077146960[9] = 0;
   out_317552265077146960[10] = 0;
   out_317552265077146960[11] = 0;
   out_317552265077146960[12] = 0;
   out_317552265077146960[13] = 0;
   out_317552265077146960[14] = 0;
   out_317552265077146960[15] = 0;
   out_317552265077146960[16] = 0;
   out_317552265077146960[17] = 0;
   out_317552265077146960[18] = 0;
   out_317552265077146960[19] = 0;
   out_317552265077146960[20] = 0;
   out_317552265077146960[21] = 0;
   out_317552265077146960[22] = 0;
   out_317552265077146960[23] = 0;
   out_317552265077146960[24] = 0;
   out_317552265077146960[25] = 1;
   out_317552265077146960[26] = 0;
   out_317552265077146960[27] = 0;
   out_317552265077146960[28] = 0;
   out_317552265077146960[29] = 0;
   out_317552265077146960[30] = 0;
   out_317552265077146960[31] = 0;
   out_317552265077146960[32] = 0;
   out_317552265077146960[33] = 0;
   out_317552265077146960[34] = 0;
   out_317552265077146960[35] = 0;
   out_317552265077146960[36] = 0;
   out_317552265077146960[37] = 0;
   out_317552265077146960[38] = 0;
   out_317552265077146960[39] = 0;
   out_317552265077146960[40] = 0;
   out_317552265077146960[41] = 0;
   out_317552265077146960[42] = 0;
   out_317552265077146960[43] = 0;
   out_317552265077146960[44] = 1;
   out_317552265077146960[45] = 0;
   out_317552265077146960[46] = 0;
   out_317552265077146960[47] = 0;
   out_317552265077146960[48] = 0;
   out_317552265077146960[49] = 0;
   out_317552265077146960[50] = 0;
   out_317552265077146960[51] = 0;
   out_317552265077146960[52] = 0;
   out_317552265077146960[53] = 0;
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
void pose_err_fun(double *nom_x, double *delta_x, double *out_6653224628849761286) {
  err_fun(nom_x, delta_x, out_6653224628849761286);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_8098305749633627628) {
  inv_err_fun(nom_x, true_x, out_8098305749633627628);
}
void pose_H_mod_fun(double *state, double *out_7496129452622912797) {
  H_mod_fun(state, out_7496129452622912797);
}
void pose_f_fun(double *state, double dt, double *out_2298217623447014302) {
  f_fun(state,  dt, out_2298217623447014302);
}
void pose_F_fun(double *state, double dt, double *out_1650013420833398839) {
  F_fun(state,  dt, out_1650013420833398839);
}
void pose_h_4(double *state, double *unused, double *out_6377460372542435176) {
  h_4(state, unused, out_6377460372542435176);
}
void pose_H_4(double *state, double *unused, double *out_3645688591262337569) {
  H_4(state, unused, out_3645688591262337569);
}
void pose_h_10(double *state, double *unused, double *out_5395510237285978927) {
  h_10(state, unused, out_5395510237285978927);
}
void pose_H_10(double *state, double *unused, double *out_7347212878757296808) {
  H_10(state, unused, out_7347212878757296808);
}
void pose_h_13(double *state, double *unused, double *out_3024673064860977580) {
  h_13(state, unused, out_3024673064860977580);
}
void pose_H_13(double *state, double *unused, double *out_433414765930004768) {
  H_13(state, unused, out_433414765930004768);
}
void pose_h_14(double *state, double *unused, double *out_341946387159583312) {
  h_14(state, unused, out_341946387159583312);
}
void pose_H_14(double *state, double *unused, double *out_317552265077146960) {
  H_14(state, unused, out_317552265077146960);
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
