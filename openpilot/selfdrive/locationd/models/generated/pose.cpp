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
void err_fun(double *nom_x, double *delta_x, double *out_7959938245931822890) {
   out_7959938245931822890[0] = delta_x[0] + nom_x[0];
   out_7959938245931822890[1] = delta_x[1] + nom_x[1];
   out_7959938245931822890[2] = delta_x[2] + nom_x[2];
   out_7959938245931822890[3] = delta_x[3] + nom_x[3];
   out_7959938245931822890[4] = delta_x[4] + nom_x[4];
   out_7959938245931822890[5] = delta_x[5] + nom_x[5];
   out_7959938245931822890[6] = delta_x[6] + nom_x[6];
   out_7959938245931822890[7] = delta_x[7] + nom_x[7];
   out_7959938245931822890[8] = delta_x[8] + nom_x[8];
   out_7959938245931822890[9] = delta_x[9] + nom_x[9];
   out_7959938245931822890[10] = delta_x[10] + nom_x[10];
   out_7959938245931822890[11] = delta_x[11] + nom_x[11];
   out_7959938245931822890[12] = delta_x[12] + nom_x[12];
   out_7959938245931822890[13] = delta_x[13] + nom_x[13];
   out_7959938245931822890[14] = delta_x[14] + nom_x[14];
   out_7959938245931822890[15] = delta_x[15] + nom_x[15];
   out_7959938245931822890[16] = delta_x[16] + nom_x[16];
   out_7959938245931822890[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_203828919578589990) {
   out_203828919578589990[0] = -nom_x[0] + true_x[0];
   out_203828919578589990[1] = -nom_x[1] + true_x[1];
   out_203828919578589990[2] = -nom_x[2] + true_x[2];
   out_203828919578589990[3] = -nom_x[3] + true_x[3];
   out_203828919578589990[4] = -nom_x[4] + true_x[4];
   out_203828919578589990[5] = -nom_x[5] + true_x[5];
   out_203828919578589990[6] = -nom_x[6] + true_x[6];
   out_203828919578589990[7] = -nom_x[7] + true_x[7];
   out_203828919578589990[8] = -nom_x[8] + true_x[8];
   out_203828919578589990[9] = -nom_x[9] + true_x[9];
   out_203828919578589990[10] = -nom_x[10] + true_x[10];
   out_203828919578589990[11] = -nom_x[11] + true_x[11];
   out_203828919578589990[12] = -nom_x[12] + true_x[12];
   out_203828919578589990[13] = -nom_x[13] + true_x[13];
   out_203828919578589990[14] = -nom_x[14] + true_x[14];
   out_203828919578589990[15] = -nom_x[15] + true_x[15];
   out_203828919578589990[16] = -nom_x[16] + true_x[16];
   out_203828919578589990[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_1815665512339055359) {
   out_1815665512339055359[0] = 1.0;
   out_1815665512339055359[1] = 0.0;
   out_1815665512339055359[2] = 0.0;
   out_1815665512339055359[3] = 0.0;
   out_1815665512339055359[4] = 0.0;
   out_1815665512339055359[5] = 0.0;
   out_1815665512339055359[6] = 0.0;
   out_1815665512339055359[7] = 0.0;
   out_1815665512339055359[8] = 0.0;
   out_1815665512339055359[9] = 0.0;
   out_1815665512339055359[10] = 0.0;
   out_1815665512339055359[11] = 0.0;
   out_1815665512339055359[12] = 0.0;
   out_1815665512339055359[13] = 0.0;
   out_1815665512339055359[14] = 0.0;
   out_1815665512339055359[15] = 0.0;
   out_1815665512339055359[16] = 0.0;
   out_1815665512339055359[17] = 0.0;
   out_1815665512339055359[18] = 0.0;
   out_1815665512339055359[19] = 1.0;
   out_1815665512339055359[20] = 0.0;
   out_1815665512339055359[21] = 0.0;
   out_1815665512339055359[22] = 0.0;
   out_1815665512339055359[23] = 0.0;
   out_1815665512339055359[24] = 0.0;
   out_1815665512339055359[25] = 0.0;
   out_1815665512339055359[26] = 0.0;
   out_1815665512339055359[27] = 0.0;
   out_1815665512339055359[28] = 0.0;
   out_1815665512339055359[29] = 0.0;
   out_1815665512339055359[30] = 0.0;
   out_1815665512339055359[31] = 0.0;
   out_1815665512339055359[32] = 0.0;
   out_1815665512339055359[33] = 0.0;
   out_1815665512339055359[34] = 0.0;
   out_1815665512339055359[35] = 0.0;
   out_1815665512339055359[36] = 0.0;
   out_1815665512339055359[37] = 0.0;
   out_1815665512339055359[38] = 1.0;
   out_1815665512339055359[39] = 0.0;
   out_1815665512339055359[40] = 0.0;
   out_1815665512339055359[41] = 0.0;
   out_1815665512339055359[42] = 0.0;
   out_1815665512339055359[43] = 0.0;
   out_1815665512339055359[44] = 0.0;
   out_1815665512339055359[45] = 0.0;
   out_1815665512339055359[46] = 0.0;
   out_1815665512339055359[47] = 0.0;
   out_1815665512339055359[48] = 0.0;
   out_1815665512339055359[49] = 0.0;
   out_1815665512339055359[50] = 0.0;
   out_1815665512339055359[51] = 0.0;
   out_1815665512339055359[52] = 0.0;
   out_1815665512339055359[53] = 0.0;
   out_1815665512339055359[54] = 0.0;
   out_1815665512339055359[55] = 0.0;
   out_1815665512339055359[56] = 0.0;
   out_1815665512339055359[57] = 1.0;
   out_1815665512339055359[58] = 0.0;
   out_1815665512339055359[59] = 0.0;
   out_1815665512339055359[60] = 0.0;
   out_1815665512339055359[61] = 0.0;
   out_1815665512339055359[62] = 0.0;
   out_1815665512339055359[63] = 0.0;
   out_1815665512339055359[64] = 0.0;
   out_1815665512339055359[65] = 0.0;
   out_1815665512339055359[66] = 0.0;
   out_1815665512339055359[67] = 0.0;
   out_1815665512339055359[68] = 0.0;
   out_1815665512339055359[69] = 0.0;
   out_1815665512339055359[70] = 0.0;
   out_1815665512339055359[71] = 0.0;
   out_1815665512339055359[72] = 0.0;
   out_1815665512339055359[73] = 0.0;
   out_1815665512339055359[74] = 0.0;
   out_1815665512339055359[75] = 0.0;
   out_1815665512339055359[76] = 1.0;
   out_1815665512339055359[77] = 0.0;
   out_1815665512339055359[78] = 0.0;
   out_1815665512339055359[79] = 0.0;
   out_1815665512339055359[80] = 0.0;
   out_1815665512339055359[81] = 0.0;
   out_1815665512339055359[82] = 0.0;
   out_1815665512339055359[83] = 0.0;
   out_1815665512339055359[84] = 0.0;
   out_1815665512339055359[85] = 0.0;
   out_1815665512339055359[86] = 0.0;
   out_1815665512339055359[87] = 0.0;
   out_1815665512339055359[88] = 0.0;
   out_1815665512339055359[89] = 0.0;
   out_1815665512339055359[90] = 0.0;
   out_1815665512339055359[91] = 0.0;
   out_1815665512339055359[92] = 0.0;
   out_1815665512339055359[93] = 0.0;
   out_1815665512339055359[94] = 0.0;
   out_1815665512339055359[95] = 1.0;
   out_1815665512339055359[96] = 0.0;
   out_1815665512339055359[97] = 0.0;
   out_1815665512339055359[98] = 0.0;
   out_1815665512339055359[99] = 0.0;
   out_1815665512339055359[100] = 0.0;
   out_1815665512339055359[101] = 0.0;
   out_1815665512339055359[102] = 0.0;
   out_1815665512339055359[103] = 0.0;
   out_1815665512339055359[104] = 0.0;
   out_1815665512339055359[105] = 0.0;
   out_1815665512339055359[106] = 0.0;
   out_1815665512339055359[107] = 0.0;
   out_1815665512339055359[108] = 0.0;
   out_1815665512339055359[109] = 0.0;
   out_1815665512339055359[110] = 0.0;
   out_1815665512339055359[111] = 0.0;
   out_1815665512339055359[112] = 0.0;
   out_1815665512339055359[113] = 0.0;
   out_1815665512339055359[114] = 1.0;
   out_1815665512339055359[115] = 0.0;
   out_1815665512339055359[116] = 0.0;
   out_1815665512339055359[117] = 0.0;
   out_1815665512339055359[118] = 0.0;
   out_1815665512339055359[119] = 0.0;
   out_1815665512339055359[120] = 0.0;
   out_1815665512339055359[121] = 0.0;
   out_1815665512339055359[122] = 0.0;
   out_1815665512339055359[123] = 0.0;
   out_1815665512339055359[124] = 0.0;
   out_1815665512339055359[125] = 0.0;
   out_1815665512339055359[126] = 0.0;
   out_1815665512339055359[127] = 0.0;
   out_1815665512339055359[128] = 0.0;
   out_1815665512339055359[129] = 0.0;
   out_1815665512339055359[130] = 0.0;
   out_1815665512339055359[131] = 0.0;
   out_1815665512339055359[132] = 0.0;
   out_1815665512339055359[133] = 1.0;
   out_1815665512339055359[134] = 0.0;
   out_1815665512339055359[135] = 0.0;
   out_1815665512339055359[136] = 0.0;
   out_1815665512339055359[137] = 0.0;
   out_1815665512339055359[138] = 0.0;
   out_1815665512339055359[139] = 0.0;
   out_1815665512339055359[140] = 0.0;
   out_1815665512339055359[141] = 0.0;
   out_1815665512339055359[142] = 0.0;
   out_1815665512339055359[143] = 0.0;
   out_1815665512339055359[144] = 0.0;
   out_1815665512339055359[145] = 0.0;
   out_1815665512339055359[146] = 0.0;
   out_1815665512339055359[147] = 0.0;
   out_1815665512339055359[148] = 0.0;
   out_1815665512339055359[149] = 0.0;
   out_1815665512339055359[150] = 0.0;
   out_1815665512339055359[151] = 0.0;
   out_1815665512339055359[152] = 1.0;
   out_1815665512339055359[153] = 0.0;
   out_1815665512339055359[154] = 0.0;
   out_1815665512339055359[155] = 0.0;
   out_1815665512339055359[156] = 0.0;
   out_1815665512339055359[157] = 0.0;
   out_1815665512339055359[158] = 0.0;
   out_1815665512339055359[159] = 0.0;
   out_1815665512339055359[160] = 0.0;
   out_1815665512339055359[161] = 0.0;
   out_1815665512339055359[162] = 0.0;
   out_1815665512339055359[163] = 0.0;
   out_1815665512339055359[164] = 0.0;
   out_1815665512339055359[165] = 0.0;
   out_1815665512339055359[166] = 0.0;
   out_1815665512339055359[167] = 0.0;
   out_1815665512339055359[168] = 0.0;
   out_1815665512339055359[169] = 0.0;
   out_1815665512339055359[170] = 0.0;
   out_1815665512339055359[171] = 1.0;
   out_1815665512339055359[172] = 0.0;
   out_1815665512339055359[173] = 0.0;
   out_1815665512339055359[174] = 0.0;
   out_1815665512339055359[175] = 0.0;
   out_1815665512339055359[176] = 0.0;
   out_1815665512339055359[177] = 0.0;
   out_1815665512339055359[178] = 0.0;
   out_1815665512339055359[179] = 0.0;
   out_1815665512339055359[180] = 0.0;
   out_1815665512339055359[181] = 0.0;
   out_1815665512339055359[182] = 0.0;
   out_1815665512339055359[183] = 0.0;
   out_1815665512339055359[184] = 0.0;
   out_1815665512339055359[185] = 0.0;
   out_1815665512339055359[186] = 0.0;
   out_1815665512339055359[187] = 0.0;
   out_1815665512339055359[188] = 0.0;
   out_1815665512339055359[189] = 0.0;
   out_1815665512339055359[190] = 1.0;
   out_1815665512339055359[191] = 0.0;
   out_1815665512339055359[192] = 0.0;
   out_1815665512339055359[193] = 0.0;
   out_1815665512339055359[194] = 0.0;
   out_1815665512339055359[195] = 0.0;
   out_1815665512339055359[196] = 0.0;
   out_1815665512339055359[197] = 0.0;
   out_1815665512339055359[198] = 0.0;
   out_1815665512339055359[199] = 0.0;
   out_1815665512339055359[200] = 0.0;
   out_1815665512339055359[201] = 0.0;
   out_1815665512339055359[202] = 0.0;
   out_1815665512339055359[203] = 0.0;
   out_1815665512339055359[204] = 0.0;
   out_1815665512339055359[205] = 0.0;
   out_1815665512339055359[206] = 0.0;
   out_1815665512339055359[207] = 0.0;
   out_1815665512339055359[208] = 0.0;
   out_1815665512339055359[209] = 1.0;
   out_1815665512339055359[210] = 0.0;
   out_1815665512339055359[211] = 0.0;
   out_1815665512339055359[212] = 0.0;
   out_1815665512339055359[213] = 0.0;
   out_1815665512339055359[214] = 0.0;
   out_1815665512339055359[215] = 0.0;
   out_1815665512339055359[216] = 0.0;
   out_1815665512339055359[217] = 0.0;
   out_1815665512339055359[218] = 0.0;
   out_1815665512339055359[219] = 0.0;
   out_1815665512339055359[220] = 0.0;
   out_1815665512339055359[221] = 0.0;
   out_1815665512339055359[222] = 0.0;
   out_1815665512339055359[223] = 0.0;
   out_1815665512339055359[224] = 0.0;
   out_1815665512339055359[225] = 0.0;
   out_1815665512339055359[226] = 0.0;
   out_1815665512339055359[227] = 0.0;
   out_1815665512339055359[228] = 1.0;
   out_1815665512339055359[229] = 0.0;
   out_1815665512339055359[230] = 0.0;
   out_1815665512339055359[231] = 0.0;
   out_1815665512339055359[232] = 0.0;
   out_1815665512339055359[233] = 0.0;
   out_1815665512339055359[234] = 0.0;
   out_1815665512339055359[235] = 0.0;
   out_1815665512339055359[236] = 0.0;
   out_1815665512339055359[237] = 0.0;
   out_1815665512339055359[238] = 0.0;
   out_1815665512339055359[239] = 0.0;
   out_1815665512339055359[240] = 0.0;
   out_1815665512339055359[241] = 0.0;
   out_1815665512339055359[242] = 0.0;
   out_1815665512339055359[243] = 0.0;
   out_1815665512339055359[244] = 0.0;
   out_1815665512339055359[245] = 0.0;
   out_1815665512339055359[246] = 0.0;
   out_1815665512339055359[247] = 1.0;
   out_1815665512339055359[248] = 0.0;
   out_1815665512339055359[249] = 0.0;
   out_1815665512339055359[250] = 0.0;
   out_1815665512339055359[251] = 0.0;
   out_1815665512339055359[252] = 0.0;
   out_1815665512339055359[253] = 0.0;
   out_1815665512339055359[254] = 0.0;
   out_1815665512339055359[255] = 0.0;
   out_1815665512339055359[256] = 0.0;
   out_1815665512339055359[257] = 0.0;
   out_1815665512339055359[258] = 0.0;
   out_1815665512339055359[259] = 0.0;
   out_1815665512339055359[260] = 0.0;
   out_1815665512339055359[261] = 0.0;
   out_1815665512339055359[262] = 0.0;
   out_1815665512339055359[263] = 0.0;
   out_1815665512339055359[264] = 0.0;
   out_1815665512339055359[265] = 0.0;
   out_1815665512339055359[266] = 1.0;
   out_1815665512339055359[267] = 0.0;
   out_1815665512339055359[268] = 0.0;
   out_1815665512339055359[269] = 0.0;
   out_1815665512339055359[270] = 0.0;
   out_1815665512339055359[271] = 0.0;
   out_1815665512339055359[272] = 0.0;
   out_1815665512339055359[273] = 0.0;
   out_1815665512339055359[274] = 0.0;
   out_1815665512339055359[275] = 0.0;
   out_1815665512339055359[276] = 0.0;
   out_1815665512339055359[277] = 0.0;
   out_1815665512339055359[278] = 0.0;
   out_1815665512339055359[279] = 0.0;
   out_1815665512339055359[280] = 0.0;
   out_1815665512339055359[281] = 0.0;
   out_1815665512339055359[282] = 0.0;
   out_1815665512339055359[283] = 0.0;
   out_1815665512339055359[284] = 0.0;
   out_1815665512339055359[285] = 1.0;
   out_1815665512339055359[286] = 0.0;
   out_1815665512339055359[287] = 0.0;
   out_1815665512339055359[288] = 0.0;
   out_1815665512339055359[289] = 0.0;
   out_1815665512339055359[290] = 0.0;
   out_1815665512339055359[291] = 0.0;
   out_1815665512339055359[292] = 0.0;
   out_1815665512339055359[293] = 0.0;
   out_1815665512339055359[294] = 0.0;
   out_1815665512339055359[295] = 0.0;
   out_1815665512339055359[296] = 0.0;
   out_1815665512339055359[297] = 0.0;
   out_1815665512339055359[298] = 0.0;
   out_1815665512339055359[299] = 0.0;
   out_1815665512339055359[300] = 0.0;
   out_1815665512339055359[301] = 0.0;
   out_1815665512339055359[302] = 0.0;
   out_1815665512339055359[303] = 0.0;
   out_1815665512339055359[304] = 1.0;
   out_1815665512339055359[305] = 0.0;
   out_1815665512339055359[306] = 0.0;
   out_1815665512339055359[307] = 0.0;
   out_1815665512339055359[308] = 0.0;
   out_1815665512339055359[309] = 0.0;
   out_1815665512339055359[310] = 0.0;
   out_1815665512339055359[311] = 0.0;
   out_1815665512339055359[312] = 0.0;
   out_1815665512339055359[313] = 0.0;
   out_1815665512339055359[314] = 0.0;
   out_1815665512339055359[315] = 0.0;
   out_1815665512339055359[316] = 0.0;
   out_1815665512339055359[317] = 0.0;
   out_1815665512339055359[318] = 0.0;
   out_1815665512339055359[319] = 0.0;
   out_1815665512339055359[320] = 0.0;
   out_1815665512339055359[321] = 0.0;
   out_1815665512339055359[322] = 0.0;
   out_1815665512339055359[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_3227627434332574510) {
   out_3227627434332574510[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_3227627434332574510[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_3227627434332574510[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_3227627434332574510[3] = dt*state[12] + state[3];
   out_3227627434332574510[4] = dt*state[13] + state[4];
   out_3227627434332574510[5] = dt*state[14] + state[5];
   out_3227627434332574510[6] = state[6];
   out_3227627434332574510[7] = state[7];
   out_3227627434332574510[8] = state[8];
   out_3227627434332574510[9] = state[9];
   out_3227627434332574510[10] = state[10];
   out_3227627434332574510[11] = state[11];
   out_3227627434332574510[12] = state[12];
   out_3227627434332574510[13] = state[13];
   out_3227627434332574510[14] = state[14];
   out_3227627434332574510[15] = state[15];
   out_3227627434332574510[16] = state[16];
   out_3227627434332574510[17] = state[17];
}
void F_fun(double *state, double dt, double *out_9161047043330639021) {
   out_9161047043330639021[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_9161047043330639021[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_9161047043330639021[2] = 0;
   out_9161047043330639021[3] = 0;
   out_9161047043330639021[4] = 0;
   out_9161047043330639021[5] = 0;
   out_9161047043330639021[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_9161047043330639021[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_9161047043330639021[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_9161047043330639021[9] = 0;
   out_9161047043330639021[10] = 0;
   out_9161047043330639021[11] = 0;
   out_9161047043330639021[12] = 0;
   out_9161047043330639021[13] = 0;
   out_9161047043330639021[14] = 0;
   out_9161047043330639021[15] = 0;
   out_9161047043330639021[16] = 0;
   out_9161047043330639021[17] = 0;
   out_9161047043330639021[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_9161047043330639021[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_9161047043330639021[20] = 0;
   out_9161047043330639021[21] = 0;
   out_9161047043330639021[22] = 0;
   out_9161047043330639021[23] = 0;
   out_9161047043330639021[24] = 0;
   out_9161047043330639021[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_9161047043330639021[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_9161047043330639021[27] = 0;
   out_9161047043330639021[28] = 0;
   out_9161047043330639021[29] = 0;
   out_9161047043330639021[30] = 0;
   out_9161047043330639021[31] = 0;
   out_9161047043330639021[32] = 0;
   out_9161047043330639021[33] = 0;
   out_9161047043330639021[34] = 0;
   out_9161047043330639021[35] = 0;
   out_9161047043330639021[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_9161047043330639021[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_9161047043330639021[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_9161047043330639021[39] = 0;
   out_9161047043330639021[40] = 0;
   out_9161047043330639021[41] = 0;
   out_9161047043330639021[42] = 0;
   out_9161047043330639021[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_9161047043330639021[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_9161047043330639021[45] = 0;
   out_9161047043330639021[46] = 0;
   out_9161047043330639021[47] = 0;
   out_9161047043330639021[48] = 0;
   out_9161047043330639021[49] = 0;
   out_9161047043330639021[50] = 0;
   out_9161047043330639021[51] = 0;
   out_9161047043330639021[52] = 0;
   out_9161047043330639021[53] = 0;
   out_9161047043330639021[54] = 0;
   out_9161047043330639021[55] = 0;
   out_9161047043330639021[56] = 0;
   out_9161047043330639021[57] = 1;
   out_9161047043330639021[58] = 0;
   out_9161047043330639021[59] = 0;
   out_9161047043330639021[60] = 0;
   out_9161047043330639021[61] = 0;
   out_9161047043330639021[62] = 0;
   out_9161047043330639021[63] = 0;
   out_9161047043330639021[64] = 0;
   out_9161047043330639021[65] = 0;
   out_9161047043330639021[66] = dt;
   out_9161047043330639021[67] = 0;
   out_9161047043330639021[68] = 0;
   out_9161047043330639021[69] = 0;
   out_9161047043330639021[70] = 0;
   out_9161047043330639021[71] = 0;
   out_9161047043330639021[72] = 0;
   out_9161047043330639021[73] = 0;
   out_9161047043330639021[74] = 0;
   out_9161047043330639021[75] = 0;
   out_9161047043330639021[76] = 1;
   out_9161047043330639021[77] = 0;
   out_9161047043330639021[78] = 0;
   out_9161047043330639021[79] = 0;
   out_9161047043330639021[80] = 0;
   out_9161047043330639021[81] = 0;
   out_9161047043330639021[82] = 0;
   out_9161047043330639021[83] = 0;
   out_9161047043330639021[84] = 0;
   out_9161047043330639021[85] = dt;
   out_9161047043330639021[86] = 0;
   out_9161047043330639021[87] = 0;
   out_9161047043330639021[88] = 0;
   out_9161047043330639021[89] = 0;
   out_9161047043330639021[90] = 0;
   out_9161047043330639021[91] = 0;
   out_9161047043330639021[92] = 0;
   out_9161047043330639021[93] = 0;
   out_9161047043330639021[94] = 0;
   out_9161047043330639021[95] = 1;
   out_9161047043330639021[96] = 0;
   out_9161047043330639021[97] = 0;
   out_9161047043330639021[98] = 0;
   out_9161047043330639021[99] = 0;
   out_9161047043330639021[100] = 0;
   out_9161047043330639021[101] = 0;
   out_9161047043330639021[102] = 0;
   out_9161047043330639021[103] = 0;
   out_9161047043330639021[104] = dt;
   out_9161047043330639021[105] = 0;
   out_9161047043330639021[106] = 0;
   out_9161047043330639021[107] = 0;
   out_9161047043330639021[108] = 0;
   out_9161047043330639021[109] = 0;
   out_9161047043330639021[110] = 0;
   out_9161047043330639021[111] = 0;
   out_9161047043330639021[112] = 0;
   out_9161047043330639021[113] = 0;
   out_9161047043330639021[114] = 1;
   out_9161047043330639021[115] = 0;
   out_9161047043330639021[116] = 0;
   out_9161047043330639021[117] = 0;
   out_9161047043330639021[118] = 0;
   out_9161047043330639021[119] = 0;
   out_9161047043330639021[120] = 0;
   out_9161047043330639021[121] = 0;
   out_9161047043330639021[122] = 0;
   out_9161047043330639021[123] = 0;
   out_9161047043330639021[124] = 0;
   out_9161047043330639021[125] = 0;
   out_9161047043330639021[126] = 0;
   out_9161047043330639021[127] = 0;
   out_9161047043330639021[128] = 0;
   out_9161047043330639021[129] = 0;
   out_9161047043330639021[130] = 0;
   out_9161047043330639021[131] = 0;
   out_9161047043330639021[132] = 0;
   out_9161047043330639021[133] = 1;
   out_9161047043330639021[134] = 0;
   out_9161047043330639021[135] = 0;
   out_9161047043330639021[136] = 0;
   out_9161047043330639021[137] = 0;
   out_9161047043330639021[138] = 0;
   out_9161047043330639021[139] = 0;
   out_9161047043330639021[140] = 0;
   out_9161047043330639021[141] = 0;
   out_9161047043330639021[142] = 0;
   out_9161047043330639021[143] = 0;
   out_9161047043330639021[144] = 0;
   out_9161047043330639021[145] = 0;
   out_9161047043330639021[146] = 0;
   out_9161047043330639021[147] = 0;
   out_9161047043330639021[148] = 0;
   out_9161047043330639021[149] = 0;
   out_9161047043330639021[150] = 0;
   out_9161047043330639021[151] = 0;
   out_9161047043330639021[152] = 1;
   out_9161047043330639021[153] = 0;
   out_9161047043330639021[154] = 0;
   out_9161047043330639021[155] = 0;
   out_9161047043330639021[156] = 0;
   out_9161047043330639021[157] = 0;
   out_9161047043330639021[158] = 0;
   out_9161047043330639021[159] = 0;
   out_9161047043330639021[160] = 0;
   out_9161047043330639021[161] = 0;
   out_9161047043330639021[162] = 0;
   out_9161047043330639021[163] = 0;
   out_9161047043330639021[164] = 0;
   out_9161047043330639021[165] = 0;
   out_9161047043330639021[166] = 0;
   out_9161047043330639021[167] = 0;
   out_9161047043330639021[168] = 0;
   out_9161047043330639021[169] = 0;
   out_9161047043330639021[170] = 0;
   out_9161047043330639021[171] = 1;
   out_9161047043330639021[172] = 0;
   out_9161047043330639021[173] = 0;
   out_9161047043330639021[174] = 0;
   out_9161047043330639021[175] = 0;
   out_9161047043330639021[176] = 0;
   out_9161047043330639021[177] = 0;
   out_9161047043330639021[178] = 0;
   out_9161047043330639021[179] = 0;
   out_9161047043330639021[180] = 0;
   out_9161047043330639021[181] = 0;
   out_9161047043330639021[182] = 0;
   out_9161047043330639021[183] = 0;
   out_9161047043330639021[184] = 0;
   out_9161047043330639021[185] = 0;
   out_9161047043330639021[186] = 0;
   out_9161047043330639021[187] = 0;
   out_9161047043330639021[188] = 0;
   out_9161047043330639021[189] = 0;
   out_9161047043330639021[190] = 1;
   out_9161047043330639021[191] = 0;
   out_9161047043330639021[192] = 0;
   out_9161047043330639021[193] = 0;
   out_9161047043330639021[194] = 0;
   out_9161047043330639021[195] = 0;
   out_9161047043330639021[196] = 0;
   out_9161047043330639021[197] = 0;
   out_9161047043330639021[198] = 0;
   out_9161047043330639021[199] = 0;
   out_9161047043330639021[200] = 0;
   out_9161047043330639021[201] = 0;
   out_9161047043330639021[202] = 0;
   out_9161047043330639021[203] = 0;
   out_9161047043330639021[204] = 0;
   out_9161047043330639021[205] = 0;
   out_9161047043330639021[206] = 0;
   out_9161047043330639021[207] = 0;
   out_9161047043330639021[208] = 0;
   out_9161047043330639021[209] = 1;
   out_9161047043330639021[210] = 0;
   out_9161047043330639021[211] = 0;
   out_9161047043330639021[212] = 0;
   out_9161047043330639021[213] = 0;
   out_9161047043330639021[214] = 0;
   out_9161047043330639021[215] = 0;
   out_9161047043330639021[216] = 0;
   out_9161047043330639021[217] = 0;
   out_9161047043330639021[218] = 0;
   out_9161047043330639021[219] = 0;
   out_9161047043330639021[220] = 0;
   out_9161047043330639021[221] = 0;
   out_9161047043330639021[222] = 0;
   out_9161047043330639021[223] = 0;
   out_9161047043330639021[224] = 0;
   out_9161047043330639021[225] = 0;
   out_9161047043330639021[226] = 0;
   out_9161047043330639021[227] = 0;
   out_9161047043330639021[228] = 1;
   out_9161047043330639021[229] = 0;
   out_9161047043330639021[230] = 0;
   out_9161047043330639021[231] = 0;
   out_9161047043330639021[232] = 0;
   out_9161047043330639021[233] = 0;
   out_9161047043330639021[234] = 0;
   out_9161047043330639021[235] = 0;
   out_9161047043330639021[236] = 0;
   out_9161047043330639021[237] = 0;
   out_9161047043330639021[238] = 0;
   out_9161047043330639021[239] = 0;
   out_9161047043330639021[240] = 0;
   out_9161047043330639021[241] = 0;
   out_9161047043330639021[242] = 0;
   out_9161047043330639021[243] = 0;
   out_9161047043330639021[244] = 0;
   out_9161047043330639021[245] = 0;
   out_9161047043330639021[246] = 0;
   out_9161047043330639021[247] = 1;
   out_9161047043330639021[248] = 0;
   out_9161047043330639021[249] = 0;
   out_9161047043330639021[250] = 0;
   out_9161047043330639021[251] = 0;
   out_9161047043330639021[252] = 0;
   out_9161047043330639021[253] = 0;
   out_9161047043330639021[254] = 0;
   out_9161047043330639021[255] = 0;
   out_9161047043330639021[256] = 0;
   out_9161047043330639021[257] = 0;
   out_9161047043330639021[258] = 0;
   out_9161047043330639021[259] = 0;
   out_9161047043330639021[260] = 0;
   out_9161047043330639021[261] = 0;
   out_9161047043330639021[262] = 0;
   out_9161047043330639021[263] = 0;
   out_9161047043330639021[264] = 0;
   out_9161047043330639021[265] = 0;
   out_9161047043330639021[266] = 1;
   out_9161047043330639021[267] = 0;
   out_9161047043330639021[268] = 0;
   out_9161047043330639021[269] = 0;
   out_9161047043330639021[270] = 0;
   out_9161047043330639021[271] = 0;
   out_9161047043330639021[272] = 0;
   out_9161047043330639021[273] = 0;
   out_9161047043330639021[274] = 0;
   out_9161047043330639021[275] = 0;
   out_9161047043330639021[276] = 0;
   out_9161047043330639021[277] = 0;
   out_9161047043330639021[278] = 0;
   out_9161047043330639021[279] = 0;
   out_9161047043330639021[280] = 0;
   out_9161047043330639021[281] = 0;
   out_9161047043330639021[282] = 0;
   out_9161047043330639021[283] = 0;
   out_9161047043330639021[284] = 0;
   out_9161047043330639021[285] = 1;
   out_9161047043330639021[286] = 0;
   out_9161047043330639021[287] = 0;
   out_9161047043330639021[288] = 0;
   out_9161047043330639021[289] = 0;
   out_9161047043330639021[290] = 0;
   out_9161047043330639021[291] = 0;
   out_9161047043330639021[292] = 0;
   out_9161047043330639021[293] = 0;
   out_9161047043330639021[294] = 0;
   out_9161047043330639021[295] = 0;
   out_9161047043330639021[296] = 0;
   out_9161047043330639021[297] = 0;
   out_9161047043330639021[298] = 0;
   out_9161047043330639021[299] = 0;
   out_9161047043330639021[300] = 0;
   out_9161047043330639021[301] = 0;
   out_9161047043330639021[302] = 0;
   out_9161047043330639021[303] = 0;
   out_9161047043330639021[304] = 1;
   out_9161047043330639021[305] = 0;
   out_9161047043330639021[306] = 0;
   out_9161047043330639021[307] = 0;
   out_9161047043330639021[308] = 0;
   out_9161047043330639021[309] = 0;
   out_9161047043330639021[310] = 0;
   out_9161047043330639021[311] = 0;
   out_9161047043330639021[312] = 0;
   out_9161047043330639021[313] = 0;
   out_9161047043330639021[314] = 0;
   out_9161047043330639021[315] = 0;
   out_9161047043330639021[316] = 0;
   out_9161047043330639021[317] = 0;
   out_9161047043330639021[318] = 0;
   out_9161047043330639021[319] = 0;
   out_9161047043330639021[320] = 0;
   out_9161047043330639021[321] = 0;
   out_9161047043330639021[322] = 0;
   out_9161047043330639021[323] = 1;
}
void h_4(double *state, double *unused, double *out_2577979133789301457) {
   out_2577979133789301457[0] = state[6] + state[9];
   out_2577979133789301457[1] = state[7] + state[10];
   out_2577979133789301457[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_7686716895312674915) {
   out_7686716895312674915[0] = 0;
   out_7686716895312674915[1] = 0;
   out_7686716895312674915[2] = 0;
   out_7686716895312674915[3] = 0;
   out_7686716895312674915[4] = 0;
   out_7686716895312674915[5] = 0;
   out_7686716895312674915[6] = 1;
   out_7686716895312674915[7] = 0;
   out_7686716895312674915[8] = 0;
   out_7686716895312674915[9] = 1;
   out_7686716895312674915[10] = 0;
   out_7686716895312674915[11] = 0;
   out_7686716895312674915[12] = 0;
   out_7686716895312674915[13] = 0;
   out_7686716895312674915[14] = 0;
   out_7686716895312674915[15] = 0;
   out_7686716895312674915[16] = 0;
   out_7686716895312674915[17] = 0;
   out_7686716895312674915[18] = 0;
   out_7686716895312674915[19] = 0;
   out_7686716895312674915[20] = 0;
   out_7686716895312674915[21] = 0;
   out_7686716895312674915[22] = 0;
   out_7686716895312674915[23] = 0;
   out_7686716895312674915[24] = 0;
   out_7686716895312674915[25] = 1;
   out_7686716895312674915[26] = 0;
   out_7686716895312674915[27] = 0;
   out_7686716895312674915[28] = 1;
   out_7686716895312674915[29] = 0;
   out_7686716895312674915[30] = 0;
   out_7686716895312674915[31] = 0;
   out_7686716895312674915[32] = 0;
   out_7686716895312674915[33] = 0;
   out_7686716895312674915[34] = 0;
   out_7686716895312674915[35] = 0;
   out_7686716895312674915[36] = 0;
   out_7686716895312674915[37] = 0;
   out_7686716895312674915[38] = 0;
   out_7686716895312674915[39] = 0;
   out_7686716895312674915[40] = 0;
   out_7686716895312674915[41] = 0;
   out_7686716895312674915[42] = 0;
   out_7686716895312674915[43] = 0;
   out_7686716895312674915[44] = 1;
   out_7686716895312674915[45] = 0;
   out_7686716895312674915[46] = 0;
   out_7686716895312674915[47] = 1;
   out_7686716895312674915[48] = 0;
   out_7686716895312674915[49] = 0;
   out_7686716895312674915[50] = 0;
   out_7686716895312674915[51] = 0;
   out_7686716895312674915[52] = 0;
   out_7686716895312674915[53] = 0;
}
void h_10(double *state, double *unused, double *out_3642728610730168886) {
   out_3642728610730168886[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_3642728610730168886[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_3642728610730168886[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_1911395006929646066) {
   out_1911395006929646066[0] = 0;
   out_1911395006929646066[1] = 9.8100000000000005*cos(state[1]);
   out_1911395006929646066[2] = 0;
   out_1911395006929646066[3] = 0;
   out_1911395006929646066[4] = -state[8];
   out_1911395006929646066[5] = state[7];
   out_1911395006929646066[6] = 0;
   out_1911395006929646066[7] = state[5];
   out_1911395006929646066[8] = -state[4];
   out_1911395006929646066[9] = 0;
   out_1911395006929646066[10] = 0;
   out_1911395006929646066[11] = 0;
   out_1911395006929646066[12] = 1;
   out_1911395006929646066[13] = 0;
   out_1911395006929646066[14] = 0;
   out_1911395006929646066[15] = 1;
   out_1911395006929646066[16] = 0;
   out_1911395006929646066[17] = 0;
   out_1911395006929646066[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_1911395006929646066[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_1911395006929646066[20] = 0;
   out_1911395006929646066[21] = state[8];
   out_1911395006929646066[22] = 0;
   out_1911395006929646066[23] = -state[6];
   out_1911395006929646066[24] = -state[5];
   out_1911395006929646066[25] = 0;
   out_1911395006929646066[26] = state[3];
   out_1911395006929646066[27] = 0;
   out_1911395006929646066[28] = 0;
   out_1911395006929646066[29] = 0;
   out_1911395006929646066[30] = 0;
   out_1911395006929646066[31] = 1;
   out_1911395006929646066[32] = 0;
   out_1911395006929646066[33] = 0;
   out_1911395006929646066[34] = 1;
   out_1911395006929646066[35] = 0;
   out_1911395006929646066[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_1911395006929646066[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_1911395006929646066[38] = 0;
   out_1911395006929646066[39] = -state[7];
   out_1911395006929646066[40] = state[6];
   out_1911395006929646066[41] = 0;
   out_1911395006929646066[42] = state[4];
   out_1911395006929646066[43] = -state[3];
   out_1911395006929646066[44] = 0;
   out_1911395006929646066[45] = 0;
   out_1911395006929646066[46] = 0;
   out_1911395006929646066[47] = 0;
   out_1911395006929646066[48] = 0;
   out_1911395006929646066[49] = 0;
   out_1911395006929646066[50] = 1;
   out_1911395006929646066[51] = 0;
   out_1911395006929646066[52] = 0;
   out_1911395006929646066[53] = 1;
}
void h_13(double *state, double *unused, double *out_4402953528620403782) {
   out_4402953528620403782[0] = state[3];
   out_4402953528620403782[1] = state[4];
   out_4402953528620403782[2] = state[5];
}
void H_13(double *state, double *unused, double *out_7547753353064543900) {
   out_7547753353064543900[0] = 0;
   out_7547753353064543900[1] = 0;
   out_7547753353064543900[2] = 0;
   out_7547753353064543900[3] = 1;
   out_7547753353064543900[4] = 0;
   out_7547753353064543900[5] = 0;
   out_7547753353064543900[6] = 0;
   out_7547753353064543900[7] = 0;
   out_7547753353064543900[8] = 0;
   out_7547753353064543900[9] = 0;
   out_7547753353064543900[10] = 0;
   out_7547753353064543900[11] = 0;
   out_7547753353064543900[12] = 0;
   out_7547753353064543900[13] = 0;
   out_7547753353064543900[14] = 0;
   out_7547753353064543900[15] = 0;
   out_7547753353064543900[16] = 0;
   out_7547753353064543900[17] = 0;
   out_7547753353064543900[18] = 0;
   out_7547753353064543900[19] = 0;
   out_7547753353064543900[20] = 0;
   out_7547753353064543900[21] = 0;
   out_7547753353064543900[22] = 1;
   out_7547753353064543900[23] = 0;
   out_7547753353064543900[24] = 0;
   out_7547753353064543900[25] = 0;
   out_7547753353064543900[26] = 0;
   out_7547753353064543900[27] = 0;
   out_7547753353064543900[28] = 0;
   out_7547753353064543900[29] = 0;
   out_7547753353064543900[30] = 0;
   out_7547753353064543900[31] = 0;
   out_7547753353064543900[32] = 0;
   out_7547753353064543900[33] = 0;
   out_7547753353064543900[34] = 0;
   out_7547753353064543900[35] = 0;
   out_7547753353064543900[36] = 0;
   out_7547753353064543900[37] = 0;
   out_7547753353064543900[38] = 0;
   out_7547753353064543900[39] = 0;
   out_7547753353064543900[40] = 0;
   out_7547753353064543900[41] = 1;
   out_7547753353064543900[42] = 0;
   out_7547753353064543900[43] = 0;
   out_7547753353064543900[44] = 0;
   out_7547753353064543900[45] = 0;
   out_7547753353064543900[46] = 0;
   out_7547753353064543900[47] = 0;
   out_7547753353064543900[48] = 0;
   out_7547753353064543900[49] = 0;
   out_7547753353064543900[50] = 0;
   out_7547753353064543900[51] = 0;
   out_7547753353064543900[52] = 0;
   out_7547753353064543900[53] = 0;
}
void h_14(double *state, double *unused, double *out_6631945602374841660) {
   out_6631945602374841660[0] = state[6];
   out_6631945602374841660[1] = state[7];
   out_6631945602374841660[2] = state[8];
}
void H_14(double *state, double *unused, double *out_7251600368667791316) {
   out_7251600368667791316[0] = 0;
   out_7251600368667791316[1] = 0;
   out_7251600368667791316[2] = 0;
   out_7251600368667791316[3] = 0;
   out_7251600368667791316[4] = 0;
   out_7251600368667791316[5] = 0;
   out_7251600368667791316[6] = 1;
   out_7251600368667791316[7] = 0;
   out_7251600368667791316[8] = 0;
   out_7251600368667791316[9] = 0;
   out_7251600368667791316[10] = 0;
   out_7251600368667791316[11] = 0;
   out_7251600368667791316[12] = 0;
   out_7251600368667791316[13] = 0;
   out_7251600368667791316[14] = 0;
   out_7251600368667791316[15] = 0;
   out_7251600368667791316[16] = 0;
   out_7251600368667791316[17] = 0;
   out_7251600368667791316[18] = 0;
   out_7251600368667791316[19] = 0;
   out_7251600368667791316[20] = 0;
   out_7251600368667791316[21] = 0;
   out_7251600368667791316[22] = 0;
   out_7251600368667791316[23] = 0;
   out_7251600368667791316[24] = 0;
   out_7251600368667791316[25] = 1;
   out_7251600368667791316[26] = 0;
   out_7251600368667791316[27] = 0;
   out_7251600368667791316[28] = 0;
   out_7251600368667791316[29] = 0;
   out_7251600368667791316[30] = 0;
   out_7251600368667791316[31] = 0;
   out_7251600368667791316[32] = 0;
   out_7251600368667791316[33] = 0;
   out_7251600368667791316[34] = 0;
   out_7251600368667791316[35] = 0;
   out_7251600368667791316[36] = 0;
   out_7251600368667791316[37] = 0;
   out_7251600368667791316[38] = 0;
   out_7251600368667791316[39] = 0;
   out_7251600368667791316[40] = 0;
   out_7251600368667791316[41] = 0;
   out_7251600368667791316[42] = 0;
   out_7251600368667791316[43] = 0;
   out_7251600368667791316[44] = 1;
   out_7251600368667791316[45] = 0;
   out_7251600368667791316[46] = 0;
   out_7251600368667791316[47] = 0;
   out_7251600368667791316[48] = 0;
   out_7251600368667791316[49] = 0;
   out_7251600368667791316[50] = 0;
   out_7251600368667791316[51] = 0;
   out_7251600368667791316[52] = 0;
   out_7251600368667791316[53] = 0;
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
void pose_err_fun(double *nom_x, double *delta_x, double *out_7959938245931822890) {
  err_fun(nom_x, delta_x, out_7959938245931822890);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_203828919578589990) {
  inv_err_fun(nom_x, true_x, out_203828919578589990);
}
void pose_H_mod_fun(double *state, double *out_1815665512339055359) {
  H_mod_fun(state, out_1815665512339055359);
}
void pose_f_fun(double *state, double dt, double *out_3227627434332574510) {
  f_fun(state,  dt, out_3227627434332574510);
}
void pose_F_fun(double *state, double dt, double *out_9161047043330639021) {
  F_fun(state,  dt, out_9161047043330639021);
}
void pose_h_4(double *state, double *unused, double *out_2577979133789301457) {
  h_4(state, unused, out_2577979133789301457);
}
void pose_H_4(double *state, double *unused, double *out_7686716895312674915) {
  H_4(state, unused, out_7686716895312674915);
}
void pose_h_10(double *state, double *unused, double *out_3642728610730168886) {
  h_10(state, unused, out_3642728610730168886);
}
void pose_H_10(double *state, double *unused, double *out_1911395006929646066) {
  H_10(state, unused, out_1911395006929646066);
}
void pose_h_13(double *state, double *unused, double *out_4402953528620403782) {
  h_13(state, unused, out_4402953528620403782);
}
void pose_H_13(double *state, double *unused, double *out_7547753353064543900) {
  H_13(state, unused, out_7547753353064543900);
}
void pose_h_14(double *state, double *unused, double *out_6631945602374841660) {
  h_14(state, unused, out_6631945602374841660);
}
void pose_H_14(double *state, double *unused, double *out_7251600368667791316) {
  H_14(state, unused, out_7251600368667791316);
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
